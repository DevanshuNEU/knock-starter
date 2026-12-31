"""Gmail's per-user rate limit (Dec 22: the 30 day calls read stopped after about 1,620 messages with 403
rateLimitExceeded). Reads are paced and wait out a rate limit (Retry-After, else a growing wait) within the client's
budget; a read that still stops keeps what it read and its place, and the next read goes on from there. A send is never
retried here. A fake Gmail that rate-limits mid-read; no network, no real sleeping."""
import io
import json
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from email.message import Message
from pathlib import Path
from unittest import mock

from outreach.interviews import backfill
from outreach.sending import gmail
from outreach.sending.mail import GmailError
from tests.test_sending_gmail import outgoing

T0 = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
LIMIT = ('{"error": {"code": 403, "errors": [{"reason": "rateLimitExceeded"}], "message": "Quota exceeded for quota '
         'metric \'Total Query Cost\' and limit \'Units per minute per user\'"}}')


def limited(status=403, retry_after=None):
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    body = LIMIT if status == 403 else '{"error": {"code": 429, "message": "Too many requests"}}'
    return urllib.error.HTTPError("https://gmail.googleapis.com/x", status, "error", headers, io.BytesIO(body.encode()))


class Clock:
    """Monotonic time that moves only when the client sleeps."""

    def __init__(self):
        self.t = 0.0
        self.sleeps: list[float] = []

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.t += seconds

    def __call__(self):
        return self.t


class Mailbox:
    """`n` messages, newest first, one a minute back from T0. `fail` maps a call number (from 1) to the error it
    raises instead of answering; `fail_from` rate-limits every call from that number on."""

    def __init__(self, n, page=100, fail=None, fail_from=None):
        self.ids = [f"g{i}" for i in range(n)]
        self.page = page
        self.fail = dict(fail or {})
        self.fail_from = fail_from
        self.calls = 0
        self.reads: list[str] = []

    def __call__(self, method, path, body, query):
        self.calls += 1
        if self.calls in self.fail:
            raise self.fail.pop(self.calls)
        if self.fail_from is not None and self.calls >= self.fail_from:
            raise limited()
        if method != "GET":
            return {"id": "sent1", "threadId": "th1"}
        if path == "/messages":
            start = int(query.get("pageToken") or 0)
            res = {"messages": [{"id": gid, "threadId": "t" + gid} for gid in self.ids[start:start + self.page]]}
            if start + self.page < len(self.ids):
                res["nextPageToken"] = str(start + self.page)
            return res
        gid = path.rsplit("/", 1)[1]
        self.reads.append(gid)
        at = T0 - timedelta(minutes=int(gid[1:]))
        return {"id": gid, "threadId": "t" + gid, "labelIds": ["INBOX"], "internalDate": str(int(at.timestamp() * 1000)),
                "payload": {"headers": [{"name": "Subject", "value": gid}]}}


def client(box, clock, budget=None):
    return gmail.GmailClient(tempfile.mkdtemp(prefix="outreach-rate-"), transport=box, token_provider=lambda: "tok",
                             sleep=clock.sleep, monotonic=clock, wait_budget=budget)


SINCE_MS = int((T0 - timedelta(days=30)).timestamp() * 1000)


class WaitTest(unittest.TestCase):
    def test_a_rate_limit_mid_read_waits_retry_after_and_the_read_finishes(self):
        clock = Clock()
        box = Mailbox(250, fail={40: limited(403, retry_after=7), 41: limited(429)})
        got = client(box, clock).all_since(SINCE_MS)
        self.assertEqual([m.gmail_message_id for m in got], box.ids)
        self.assertEqual(clock.sleeps, [7.0, 2.0])  # Retry-After, then the growing wait (1, 2, 4 ...) of a second try

    def test_without_retry_after_the_wait_grows(self):
        clock = Clock()
        box = Mailbox(5, fail={3: limited(), 4: limited(), 5: limited()})
        client(box, clock).all_since(SINCE_MS)
        self.assertEqual(clock.sleeps, [1.0, 2.0, 4.0])

    def test_reads_are_paced_under_the_per_minute_quota(self):
        clock = Clock()
        box = Mailbox(1500, page=500)
        got = client(box, clock).all_since(SINCE_MS)
        self.assertEqual(len(got), 1500)
        units = 1500 * 5 + 3 * 5
        self.assertGreaterEqual(clock.t, 60 * (units // gmail.PACE_UNITS))  # it waited, so no minute went over
        self.assertTrue(all(s <= 60 for s in clock.sleeps))

    def test_a_send_is_never_retried_or_paced(self):
        clock = Clock()
        box = Mailbox(0, fail={1: limited(429)})
        with self.assertRaises(GmailError) as cm:
            client(box, clock).send(outgoing())
        self.assertEqual((cm.exception.kind, clock.sleeps, box.calls), ("rate_limit", [], 1))

    def test_the_regular_inbound_read_waits_too(self):
        clock = Clock()
        box = Mailbox(3)
        c = client(box, clock)
        history = {"history": [{"id": "9", "messagesAdded": [{"message": {"id": "g1", "threadId": "tg1"}}]}],
                   "historyId": "10"}
        answers = iter([limited(429), history])

        def handler(method, path, body, query):
            if path == "/history":
                box.calls += 1
                a = next(answers)
                if isinstance(a, Exception):
                    raise a
                return a
            return box(method, path, body, query)
        c._transport = handler
        page = c.history("5")
        self.assertEqual(([a.gmail_message_id for a in page.added], clock.sleeps), (["g1"], [1.0]))
        self.assertEqual(c.message("g1").gmail_message_id, "g1")


class StopAndGoOnTest(unittest.TestCase):
    def test_past_the_budget_the_read_stops_with_what_it_read_and_its_place(self):
        clock = Clock()
        box = Mailbox(250, fail_from=160)
        with self.assertRaises(gmail.ReadStopped) as cm:
            client(box, clock, budget=30).all_since(SINCE_MS)
        stopped = cm.exception
        self.assertEqual(stopped.kind, "rate_limit")
        self.assertEqual(len(stopped.found), len(box.reads))
        self.assertEqual(stopped.resume["page_token"], "100")
        self.assertLessEqual(sum(clock.sleeps), 30)
        box.fail_from = None
        rest = client(box, Clock()).all_since(SINCE_MS, resume=stopped.resume)
        ids = [m.gmail_message_id for m in stopped.found] + [m.gmail_message_id for m in rest]
        self.assertEqual(ids, box.ids)  # every message once, none missed

    def test_the_backfill_saves_its_place_says_so_and_the_next_run_goes_on_from_there(self):
        place = Path(tempfile.mkdtemp(prefix="outreach-place-")) / "calls-read-place.dry-run.json"
        box = Mailbox(250, fail_from=160)
        since = T0 - timedelta(days=30)
        with mock.patch.object(backfill, "GMAIL_WAIT", 10.0):
            cursors = backfill._Cursors(place, T0)
            first, error, resumed = backfill._gmail_read(client(box, Clock(), budget=0), "sam@school.example", since,
                                                         cursors)
            cursors.save()
        self.assertFalse(resumed)
        self.assertIn("stopped after", error)
        self.assertIn("the next run goes on from where it stopped", error)
        self.assertEqual(json.loads(place.read_text())["sam@school.example"]["page_token"], "100")
        box.fail_from = None
        cursors = backfill._Cursors(place, T0 + timedelta(hours=1))
        rest, error, resumed = backfill._gmail_read(client(box, Clock()), "sam@school.example", since, cursors)
        cursors.save()
        self.assertEqual((error, resumed), ("", True))
        self.assertEqual([m.gmail_message_id for m in first + rest], box.ids)
        self.assertFalse(place.exists())  # finished: the place is cleared
        report = backfill.Report(read={"sam@school.example": len(rest)}, resumed={"sam@school.example"})
        self.assertEqual(backfill.report_lines(report)[0],
                         f"Read {len(rest)} messages on sam@school.example, going on from where the last run stopped.")

    def test_an_old_or_refused_place_is_read_from_the_top(self):
        place = Path(tempfile.mkdtemp(prefix="outreach-place-")) / "p.json"
        place.write_text(json.dumps({"sam@school.example": {"page_token": "100", "done": [],
                                                            "saved_at": "2026-12-01T00:00:00Z"}}))
        self.assertIsNone(backfill._Cursors(place, T0).get("sam@school.example"))
        box = Mailbox(150)
        refused = urllib.error.HTTPError("https://x", 400, "bad", Message(), io.BytesIO(b'{"error": "bad token"}'))
        box.fail = {1: refused}
        place.write_text(json.dumps({"sam@school.example": {"page_token": "100", "done": [],
                                                            "saved_at": "2026-12-22T11:00:00Z"}}))
        cursors = backfill._Cursors(place, T0)
        got, error, resumed = backfill._gmail_read(client(box, Clock()), "sam@school.example",
                                                   T0 - timedelta(days=30), cursors)
        self.assertEqual(([m.gmail_message_id for m in got], error, resumed), (box.ids, "", False))


if __name__ == "__main__":
    unittest.main()
