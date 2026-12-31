"""Calls read from his mail on the API (Dec 21): `GET /api/interviews/calls`, his Keep and Not a call, and the summary's
next date and new call count. Scratch store, made-up companies, example addresses."""
from datetime import datetime, timezone

from outreach.interviews import calls
from outreach.sending.mail import MessageMeta
from outreach.store import transaction
from tests import apiseed as s
from tests.apitest import NOW, ApiCase
from tests.hiretest import use_made_up_domains

SUBJECT = "Appointment booked: Recruiter call (Sam Doe) @ Mon Nov 16, 2026 11:30am - 11:50am (EST) (sam@x.example)"


class CallsApiTest(ApiCase):
    def setUp(self):
        super().setUp()
        use_made_up_domains(self)
        self.fern = s.company(self.conn, "Fernvale", "working")
        m = MessageMeta(gmail_message_id="m1", thread_id="", from_addr="Fernvale <x@hire.example>",
                        to_addr="sam@x.example", subject=SUBJECT, labels=("INBOX",), headers={}, snippet="",
                        internal_ms=int(datetime(2026, 11, 9, tzinfo=timezone.utc).timestamp() * 1000))
        with transaction(self.conn):
            calls.observe(self.conn, 1, m, own=False, touch_id=None, now=NOW)

    def test_the_new_call_is_listed_in_plain_words(self):
        got = self.get("/api/interviews/calls")
        self.assertEqual(got.status_code, 200, got.text)
        [row] = got.json()["new"]
        self.assertEqual({k: row[k] for k in ("companyName", "when", "callOn", "minutes", "channelLabel", "stageLabel",
                                              "signalLabel", "revision")},
                         {"companyName": "Fernvale", "when": "Mon Nov 16 11:30am", "callOn": "2026-11-16",
                          "minutes": 20, "channelLabel": "Application", "stageLabel": "First call",
                          "signalLabel": "Booked call", "revision": 1})
        self.assertEqual(got.json()["ahead"], [])
        self.assertEqual(self.get("/api/summary").json()["interviewing"]["new_calls"], 1)

    def test_keep_moves_it_ahead_and_the_summary_shows_the_next_date(self):
        [row] = self.get("/api/interviews/calls").json()["new"]
        res = self.post(f"/api/interviews/calls/{row['callId']}", {"action": "keep", "revision": 1})
        self.assertEqual(res.status_code, 200, res.text)
        got = self.get("/api/interviews/calls").json()
        self.assertEqual((got["new"], [r["when"] for r in got["ahead"]]), ([], ["Mon Nov 16 11:30am"]))
        interviewing = self.get("/api/summary").json()["interviewing"]
        self.assertEqual((interviewing["new_calls"], interviewing["count"]), (0, 1))
        self.assertEqual(interviewing["companies"][0]["next_on"], "2026-11-16")
        again = self.post(f"/api/interviews/calls/{row['callId']}", {"action": "keep", "revision": 1})
        self.assertEqual(again.status_code, 409, again.text)

    def test_not_a_call_records_nothing(self):
        [row] = self.get("/api/interviews/calls").json()["new"]
        res = self.post(f"/api/interviews/calls/{row['callId']}", {"action": "dismiss", "revision": 1})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.get("/api/interviews/calls").json(), {"new": [], "ahead": [], "changes": []})
        self.assertEqual(self.conn.execute("SELECT count(*) FROM interview_record").fetchone()[0], 0)

    def test_an_unknown_call_is_not_found(self):
        res = self.post("/api/interviews/calls/999", {"action": "keep", "revision": 1})
        self.assertEqual(res.status_code, 404, res.text)


class CallChangesApiTest(ApiCase):
    """Cancels and moves (Dec 22, migration 0032): listed in plain words, his Keep as cancelled clears the next date."""

    def setUp(self):
        super().setUp()
        use_made_up_domains(self)
        self.fern = s.company(self.conn, "Fernvale", "working")
        s.person(self.conn, self.fern, email="lee@fernvale.example")
        s._insert(self.conn, "interview_record", {"company_id": self.fern, "channel": "inbound", "stage": "first_call",
                                                  "source": "his file", "first_call_on": "2026-11-16",
                                                  "recorded_at": "2026-11-01T12:00:00Z"})
        m = MessageMeta(gmail_message_id="c1", thread_id="", from_addr="Lee <lee@fernvale.example>",
                        to_addr="sam@x.example", labels=("INBOX",), headers={}, snippet="",
                        subject="Canceled event: Intro call @ Mon Nov 16, 2026 11am - 11:30am (EST)",
                        internal_ms=int(datetime(2026, 11, 9, tzinfo=timezone.utc).timestamp() * 1000))
        with transaction(self.conn):
            calls.observe(self.conn, 1, m, own=False, touch_id=None, now=NOW)

    def test_the_cancel_is_listed_and_counted(self):
        [row] = self.get("/api/interviews/calls").json()["changes"]
        self.assertEqual({k: row[k] for k in ("companyName", "kind", "oldOn", "oldWhen", "newWhen", "signalLabel",
                                              "revision")},
                         {"companyName": "Fernvale", "kind": "cancel", "oldOn": "2026-11-16", "oldWhen": "Mon Nov 16",
                          "newWhen": None, "signalLabel": "Calendar notice", "revision": 1})
        interviewing = self.get("/api/summary").json()["interviewing"]
        self.assertEqual((interviewing["call_changes"], interviewing["companies"][0]["next_on"]), (1, "2026-11-16"))

    def test_keep_as_cancelled_clears_the_next_date_and_a_second_click_conflicts(self):
        [row] = self.get("/api/interviews/calls").json()["changes"]
        res = self.post(f"/api/interviews/call-changes/{row['changeId']}", {"action": "keep", "revision": 1})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.get("/api/interviews/calls").json()["changes"], [])
        interviewing = self.get("/api/summary").json()["interviewing"]
        self.assertEqual((interviewing["call_changes"], interviewing["companies"][0]["next_on"]), (0, None))
        again = self.post(f"/api/interviews/call-changes/{row['changeId']}", {"action": "dismiss", "revision": 1})
        self.assertEqual(again.status_code, 409, again.text)

    def test_not_right_keeps_the_date(self):
        [row] = self.get("/api/interviews/calls").json()["changes"]
        res = self.post(f"/api/interviews/call-changes/{row['changeId']}", {"action": "dismiss", "revision": 1})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.get("/api/summary").json()["interviewing"]["companies"][0]["next_on"], "2026-11-16")
        self.assertEqual(self.post("/api/interviews/call-changes/999", {"action": "keep", "revision": 1}).status_code,
                         404)
