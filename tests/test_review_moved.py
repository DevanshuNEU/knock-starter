"""Job boards that moved (Dec 22, his words: "if the job boards aren't working then let me know. Just add them to the
Needs You page"): one Needs-you item per company whose board address is gone, raised by the sweep from board health,
and his three answers (a careers link, stopped hiring or closed, not now) through reboard's own code.

Made-up companies on a scratch store; nothing here reaches the network.
"""
import json
from dataclasses import replace

from outreach.review import moved
from outreach.review.config import load_review_config
from outreach.review.errors import ReviewError
from outreach.review.triggers import sweep_needs_you
from tests import apiseed as s
from tests.apitest import ApiCase

NOW = "2026-12-22T16:00:00Z"
NOV = "2026-11-01T00:00:00Z"
GONE = "HTTP 404 from https://api.ashbyhq.com/posting-api/job-board/{t}"


class MovedCase(ApiCase):
    def setUp(self):
        super().setUp()
        self.set_now(NOW)
        self.kicks = []
        self.app.state.kick_crawl = lambda: self.kicks.append(1) or "started"

    def dead(self, company_id, ats="ashby", token="examplegone", *, error=None, since=NOV):
        """A board whose address answers 404 since `since`."""
        board = s.board(self.conn, company_id, ats=ats, token=token, last_read="error", error_streak=9,
                        last_read_at="2026-12-22T10:00:00Z")
        self.conn.execute("UPDATE board SET last_error = ?, streak_since = ? WHERE board_id = ?",
                          (error or GONE.format(t=token), since, board))
        return board

    def sweep(self, at=NOW):
        return sweep_needs_you(self.conn, now=at)

    def items(self, state=None):
        sql = "SELECT * FROM review_item WHERE kind = 'board_moved'"
        rows = self.conn.execute(sql + (" AND state = ?" if state else "") + " ORDER BY review_id",
                                 (state,) if state else ()).fetchall()
        return rows

    def board_row(self, board_id):
        return self.conn.execute("SELECT * FROM board WHERE board_id = ?", (board_id,)).fetchone()

    def one(self):
        (item,) = self.items("open")
        return item


class Raise(MovedCase):
    def test_one_item_per_company_whatever_he_is_working_and_never_counted_red(self):
        acme = s.company(self.conn, "Acme")
        first = self.dead(acme, token="acmeold")
        self.dead(acme, "lever", "acmelever", error="HTTP 404 from both the US and the EU Lever hosts")
        other = s.company(self.conn, "Other")
        self.dead(other, "workday", "other.wd5/External", error="HTTP 429 from https://x")  # refused, not gone
        young = s.company(self.conn, "Young")
        self.dead(young, token="youngold", since="2026-12-22T09:00:00Z")  # out for hours, not a day
        barred = s.company(self.conn, "Barred")
        self.dead(barred, token="barredold")
        s._insert(self.conn, "no_go", {"company_id": barred, "reason": "not_a_fit", "source": "owner",
                                       "created_at": s.T0})
        report = self.sweep()
        self.assertEqual(report.raised.get("board_moved"), 1)
        item = self.one()
        self.assertEqual((item["company_id"], item["board_id"], item["evidence_key"], item["raised_by"]),
                         (acme, first, f"board-moved:{first}", "crawler"))
        self.assertIn("Ashby board address stopped working, and 1 more", item["reason"])
        view = self.get("/api/needs-you").json()
        listed = [i for i in view["open"] if i["kind"] == "board_moved"]
        self.assertEqual(len(listed), 1)  # Acme is not a company he is working, and it is listed all the same
        self.assertFalse(listed[0]["needsHim"])
        self.assertEqual(self.get("/api/shell").json()["openReviewItems"], 0)
        self.assertEqual(view["dataGaps"], [])

    def test_a_second_sweep_raises_nothing_and_a_board_that_reads_again_clears_it(self):
        acme = s.company(self.conn, "Acme")
        board = self.dead(acme)
        self.sweep()
        self.assertEqual(self.sweep().raised.get("board_moved"), None)
        self.assertEqual(len(self.items()), 1)
        self.conn.execute("UPDATE board SET last_read = 'ok', error_streak = 0, last_error = '', "
                          "last_good_read_at = ? WHERE board_id = ?", (NOW, board))
        self.assertEqual(self.sweep().cleared.get("board_moved"), 1)
        (item,) = self.items()
        self.assertEqual((item["state"], item["resolution"]), ("resolved", "cleared"))
        # It dies again: the same item comes back open.
        self.conn.execute("UPDATE board SET last_read = 'error', error_streak = 3, last_error = ?, "
                          "last_good_read_at = ? WHERE board_id = ?", (GONE.format(t="examplegone"), NOV, board))
        self.sweep()
        self.assertEqual([r["state"] for r in self.items()], ["open"])

    def test_a_board_item_about_a_dead_board_is_listed_once_as_the_moved_board(self):
        acme = s.company(self.conn, "Acme", "working")
        board = self.dead(acme)
        s.review(self.conn, acme, "board_unreadable", board_id=board, raised_by="crawler")
        self.sweep()
        kinds = [i["kind"] for i in self.get("/api/needs-you").json()["open"]]
        self.assertEqual(kinds, ["board_moved"])


class Shows(MovedCase):
    def test_the_item_shows_the_old_board_what_was_found_what_it_cost_and_where_to_look(self):
        acme = s.company(self.conn, "Acme Robotics")
        s.evidence(self.conn, acme, "domain", "acme.example")
        board = self.dead(acme, token="acmeold")
        posting = s.posting(self.conn, acme, board_id=board, first_seen_at="2026-10-15T00:00:00Z")
        s.decision(self.conn, posting)
        self.conn.execute("UPDATE posting SET list_at = first_seen_at WHERE posting_id = ?", (posting,))
        s._insert(self.conn, "event", {"at": NOW, "recorded_at": NOW, "entity": "board", "entity_id": board,
                                       "company_id": acme, "kind": "checked_by_hand", "actor": "claude",
                                       "detail": json.dumps({"text": "The company's own site still links it."})})
        self.sweep()
        item = next(i for i in self.get("/api/needs-you").json()["open"] if i["kind"] == "board_moved")
        moved_ = item["moved"]
        self.assertEqual(moved_["fittingPerMonth"], 1)
        self.assertEqual(moved_["site"], "https://acme.example")
        self.assertIn("Acme+Robotics+careers", moved_["search"])
        (b,) = moved_["boards"]
        self.assertEqual((b["system"], b["token"], b["address"], b["found"], b["outSince"]),
                         ("Ashby", "acmeold", "https://jobs.ashbyhq.com/acmeold",
                          "The company's own site still links it.", NOV))
        self.assertEqual(b["error"], "The board address answers 404, not found.")

    def test_an_item_whose_board_health_no_longer_lists_as_dead_still_shows_its_board(self):
        acme = s.company(self.conn, "Acme")
        board = self.dead(acme, token="acmeold")
        self.sweep()
        # Before the next sweep, the board's error turns into a refusal: health no longer counts it dead, and the
        # open item falls back to the board it names (Dec 22: this crashed Needs you with a 500).
        self.conn.execute("UPDATE board SET last_error = 'HTTP 429 from https://x' WHERE board_id = ?", (board,))
        res = self.get("/api/needs-you")
        self.assertEqual(res.status_code, 200)
        item = next(i for i in res.json()["open"] if i["kind"] == "board_moved")
        (b,) = item["moved"]["boards"]
        self.assertEqual((b["token"], b["outSince"]), ("acmeold", NOV))


class Answers(MovedCase):
    def setUp(self):
        super().setUp()
        self.acme = s.company(self.conn, "Acme")
        self.old = self.dead(self.acme)
        self.posting = s.posting(self.conn, self.acme, board_id=self.old)
        self.sweep()
        self.item = self.one()

    def answer(self, body, revision=None, key=None):
        payload = {"revision": self.item["revision"] if revision is None else revision, **body}
        return self.post(f"/api/review/{self.item['review_id']}/moved", payload, key=key)

    def test_a_board_link_saves_the_board_through_reboard_and_reads_it_at_once(self):
        res = self.answer({"answer": "link", "url": "jobs.ashbyhq.com/AcmeNew?utm=x"})
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual((body["result"], body["given"]["system"], body["given"]["token"], body["given"]["state"]),
                         ("board", "Ashby", "acmenew", "waiting"))
        self.assertEqual(self.kicks, [1])
        new = self.conn.execute("SELECT * FROM board WHERE ats = 'ashby' AND token = 'acmenew'").fetchone()
        self.assertEqual((new["company_id"], new["active"], new["found_by"], new["next_read_at"]),
                         (self.acme, 1, "hand", None))
        self.assertEqual(self.board_row(self.old)["active"], 0)
        self.assertEqual(self.conn.execute("SELECT close_reason FROM posting WHERE posting_id = ?",
                                           (self.posting,)).fetchone()[0], "hand")
        event = self.conn.execute("SELECT actor, detail FROM event WHERE kind = 'replaced' AND entity_id = ?",
                                  (self.old,)).fetchone()
        self.assertEqual(event["actor"], "owner")
        self.assertIn("He gave this link in Needs you", json.loads(event["detail"])["evidence"])
        item = self.conn.execute("SELECT * FROM review_item WHERE review_id = ?", (self.item["review_id"],)).fetchone()
        self.assertEqual((item["state"], item["resolution"]), ("resolved", "field_edited"))
        self.assertEqual(item["resolution_note"], "New Ashby board acmenew from your link")
        # The crawler reads it: Needs you says what it found.
        self.conn.execute("UPDATE board SET last_read = 'ok', last_read_at = ?, streak_since = ?, "
                          "last_good_read_at = ? WHERE board_id = ?", (NOW, NOW, NOW, new["board_id"]))
        fits = s.posting(self.conn, self.acme, board_id=new["board_id"])
        s.decision(self.conn, fits)
        senior = s.posting(self.conn, self.acme, "Staff Engineer", board_id=new["board_id"])
        s.decision(self.conn, senior, level_tier="senior", level_ok=0)
        self.changed()
        (given,) = self.get("/api/needs-you").json()["boardsGiven"]
        self.assertEqual((given["company"], given["state"], given["openJobs"], given["fitting"]),
                         ("Acme", "read", 2, 1))
        # A second answer is refused, and the same key answers the same.
        again = self.answer({"answer": "not_now"})
        self.assertEqual(again.json()["code"], "not_allowed")

    def test_the_dead_address_itself_is_refused_and_nothing_is_written(self):
        before = self.conn.execute("SELECT count(*) FROM event").fetchone()[0]
        res = self.answer({"answer": "link", "url": "https://jobs.ashbyhq.com/examplegone"})
        self.assertEqual(res.status_code, 400)
        self.assertIn("address that stopped working", res.json()["message"])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM event").fetchone()[0], before)
        self.assertEqual(self.one()["state"], "open")
        self.assertEqual(self.kicks, [])

    def test_text_that_is_not_a_web_address_is_refused(self):
        for text in ("", "not a link", "ftp://acme.example/jobs", "https://localhost/jobs"):
            with self.subTest(text=text):
                res = self.answer({"answer": "link", "url": text})
                self.assertEqual(res.json()["code"], "bad_request", res.text)
        self.assertEqual(self.one()["state"], "open")

    def test_a_plain_careers_page_is_watched_and_the_dead_board_stops(self):
        res = self.answer({"answer": "link", "url": "https://Acme.example/careers#open"})
        body = res.json()
        self.assertEqual((body["result"], body["given"]["state"], body["given"]["url"]),
                         ("watched", "watched", "https://acme.example/careers"))
        self.assertEqual(self.kicks, [])
        page = self.conn.execute("SELECT url, next_fetch_at FROM watched_page WHERE company_id = ?",
                                 (self.acme,)).fetchone()
        self.assertEqual(tuple(page), ("https://acme.example/careers", None))
        self.assertEqual(self.board_row(self.old)["active"], 0)
        detached = self.conn.execute("SELECT detail FROM event WHERE kind = 'board_detached' AND entity_id = ?",
                                     (self.old,)).fetchone()
        self.assertEqual(json.loads(detached[0])["why"], "own_site")

    def test_a_board_kind_with_no_reader_is_saved_and_its_page_watched(self):
        body = self.answer({"answer": "link", "url": "https://jobs.gem.com/acme"}).json()
        self.assertEqual((body["result"], body["given"]["state"]), ("board", "no_reader"))
        self.assertEqual(self.kicks, [])
        self.assertIsNotNone(self.conn.execute("SELECT 1 FROM board WHERE ats = 'gem' AND token = 'acme'").fetchone())
        self.assertIsNotNone(self.conn.execute("SELECT 1 FROM watched_page WHERE company_id = ?",
                                               (self.acme,)).fetchone())

    def test_a_board_another_company_reads_never_moves_and_asks_a_duplicate_question(self):
        other = s.company(self.conn, "Acme Inc")
        s.board(self.conn, other, ats="ashby", token="acmeinc")
        body = self.answer({"answer": "link", "url": "https://jobs.ashbyhq.com/acmeinc"}).json()
        self.assertEqual((body["result"], body["given"]["state"]), ("merge", "merge"))
        self.assertIn("Acme Inc", body["note"])
        self.assertEqual(self.conn.execute("SELECT company_id FROM board WHERE token = 'acmeinc'").fetchone()[0], other)
        self.assertEqual(self.board_row(self.old)["active"], 0)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM review_item WHERE kind = 'merge_candidate'")
                         .fetchone()[0], 1)

    def test_stopped_hiring_stops_the_board_with_his_word_and_deletes_nothing(self):
        boards = self.conn.execute("SELECT count(*) FROM board").fetchone()[0]
        body = self.answer({"answer": "stopped", "said": "Their site says they shut down in November."}).json()
        self.assertEqual(body["result"], "stopped")
        self.assertEqual(self.board_row(self.old)["active"], 0)
        detail = json.loads(self.conn.execute("SELECT detail FROM event WHERE kind = 'board_detached' "
                                              "AND entity_id = ?", (self.old,)).fetchone()[0])
        self.assertEqual(detail["why"], "stopped")
        self.assertIn("shut down in November", detail["evidence"])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM board").fetchone()[0], boards)
        self.assertEqual(self.conn.execute("SELECT status FROM company WHERE company_id = ?",
                                           (self.acme,)).fetchone()[0], "candidate")
        self.sweep()
        self.assertEqual(self.items("open"), [])

    def test_not_now_keeps_it_and_it_comes_back_after_thirty_days(self):
        body = self.answer({"answer": "not_now"}).json()
        self.assertEqual((body["result"], body["backOn"]), ("not_now", "2027-01-21T16:00:00Z"))
        self.assertEqual(self.board_row(self.old)["active"], 1)  # nothing changes on the board
        self.sweep("2027-01-21T15:00:00Z")
        self.assertEqual(self.items("open"), [])
        self.sweep("2027-01-21T16:30:00Z")
        back = self.one()
        self.assertEqual(back["evidence_key"], f"board-moved:{self.old}:again:2026-12-22")
        self.set_now("2027-01-21T16:30:00Z")
        item = next(i for i in self.get("/api/needs-you").json()["open"] if i["kind"] == "board_moved")
        self.assertEqual(item["reopened"]["previous"], "you said not now on Dec 22")

    def test_not_now_can_be_undone_from_resolved(self):
        body = self.answer({"answer": "not_now"}).json()
        resolved = self.get("/api/needs-you").json()["resolvedThisWeek"]
        self.assertEqual([(r["kind"], r["canUndo"]) for r in resolved], [("board_moved", True)])
        res = self.post(f"/api/review/{self.item['review_id']}/reopen", {"revision": body["revision"]})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.one()["review_id"], self.item["review_id"])

    def test_the_other_fixes_are_refused_with_plain_words(self):
        res = self.post(f"/api/review/{self.item['review_id']}/resolve",
                        {"fix": {"kind": "ok"}, "revision": self.item["revision"]})
        self.assertEqual(res.json()["code"], "not_allowed")
        self.assertIn("new link", res.json()["message"])

    def test_a_stale_revision_is_a_conflict(self):
        self.assertEqual(self.answer({"answer": "not_now"}, revision=7).json()["code"], "conflict")


class BoardOfLink(MovedCase):
    def test_links_name_their_board_or_the_page(self):
        cases = {
            "https://job-boards.greenhouse.io/acme/jobs/123": ("board", "greenhouse", "acme"),
            "jobs.lever.co/acme": ("board", "lever", "acme"),
            "https://acme.wd5.myworkdayjobs.com/en-US/External": ("board", "workday", "acme.wd5/External"),
            "https://jobs.jobvite.com/acme/jobs": ("board", "jobvite", "acme"),
            "https://acme.example/careers": ("page", None, None),
        }
        for text, (kind, ats, token) in cases.items():
            with self.subTest(text=text):
                found = moved.board_of_link(text)
                self.assertEqual((found.kind, found.ref.ats if found.ref else None,
                                  found.ref.token if found.ref else None), (kind, ats, token))
        with self.assertRaises(ReviewError):
            moved.board_of_link("two words")

    def test_not_now_days_come_from_the_config(self):
        acme = s.company(self.conn, "Acme")
        self.dead(acme)
        self.sweep()
        item = self.one()
        cfg = replace(load_review_config(), not_now_days=2)
        done = moved.answer_not_now(self.conn, item["review_id"], revision=item["revision"], now=NOW, cfg=cfg)
        self.assertEqual(done.back_on, "2026-12-24T16:00:00Z")
