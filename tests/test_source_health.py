"""Board health on Today (job plan step 8): every job source failing more than a day, grouped by what failed, with how
long, what it cost and what happens next; readers off on purpose as one quiet line."""
import json
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from unittest import mock

from outreach.crawl.config import load_crawl_config
from outreach.crawl import comeback, recheck
from outreach.crawl.daily.config import load_daily_config
from outreach.pipeline.source_health import cause, source_health
from tests import apiseed as s
from tests.apitest import NOW, ApiCase

DAY_AGO = "2026-11-09T15:00:00Z"  # 24 h 14 min before NOW
HOURS_AGO = "2026-11-10T03:00:00Z"
OCT = "2026-10-20T12:00:00Z"


class Cause(unittest.TestCase):
    def test_each_error_says_what_failed(self):
        cases = {
            "HTTP 429 from https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/External/jobs": "refused",
            "HTTP 403": "refused",
            "stopped for the day: HTTP 429": "refused",
            "HTTP 404 from https://api.ashbyhq.com/posting-api/job-board/acme": "dead",
            "HTTP 422 from https://acme.wd1.myworkdayjobs.com/x": "dead",
            "redirect 302 from https://acme.bamboohr.com/careers/list": "dead",
            # Workday's weekend maintenance: all 80 of its 303 answers since October came on a Saturday (2026-12-26).
            "redirect 303 from https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/External/jobs": "stopped",
            "no answer: HTTP 302 with no address to go to from https://acme.fa.oraclecloud.com/x": "stopped",
            "the JazzHR career page is inactive": "dead",
            "'careers.acme.com' is not a valid teamtailor token": "dead",
            "fetch failed: network: https://boards-api.eu.greenhouse.io/v1/boards/acme/jobs: <urlopen error>": "dead",
            "fetch failed: timeout: https://acme.jibeapply.com/api/jobs": "stopped",
            "fetch failed: network: https://api.lever.co/v0/postings/acme": "stopped",
            "HTTP 503 from https://jobs.lever.co/acme": "stopped",
            "stopped for the day: no answer (network)": "stopped",
            "fetch failed: too_large: 21444065 bytes over 20000000": "unreadable",
            "list capped: 2000 postings and no jobFamilyGroup facet": "unreadable",
            "TotalJobsCount moved from 9865 to 0 during the read": "unreadable",
            "robots.txt on careers.acme.com does not allow /sitemap.xml": "unreadable",
        }
        for error, kind in cases.items():
            with self.subTest(error=error):
                self.assertEqual(cause(error), kind)


class SourceHealth(ApiCase):
    def setUp(self):
        super().setUp()
        base = load_crawl_config()
        # The calendar and the gate have their own tests below.
        self.cfg = replace(base, quiet_until={}, ats_back={}, ats_test={}, workday_gate=replace(base.workday_gate, gated=()), ats_off={"smartrecruiters": "robots.txt allows only one bot",
                                          "icims": "servers stopped answering; turn back on when they connect"})
        self.daily = replace(load_daily_config(), off={})

    def board(self, name, ats="ashby", token=None, *, error="HTTP 404 from https://x", since=DAY_AGO,
              good=None, read="error", status="candidate", streak=None):
        company = s.company(self.conn, name, status=status)
        board = s.board(self.conn, company, ats=ats, token=token, last_read=read,
                        error_streak=int(read == "error") if streak is None else streak, last_read_at=HOURS_AGO)
        self.conn.execute("UPDATE board SET last_error = ?, streak_since = ?, last_good_read_at = ? WHERE board_id = ?",
                          (error if read == "error" else "", since, good, board))
        return company, board

    def fitting(self, company, board, at, **decision):
        posting = s.posting(self.conn, company, board_id=board, first_seen_at=at)
        self.conn.execute("UPDATE posting SET list_at = ? WHERE posting_id = ?", (at, posting))
        s.decision(self.conn, posting, **decision)
        return posting

    def health(self):
        return source_health(self.conn, NOW, self.cfg, self.daily)

    def test_a_board_failing_a_day_is_out_and_one_failing_hours_is_not(self):
        self.board("Old", since=DAY_AGO)
        self.board("New", since=HOURS_AGO)
        self.board("Fine", read="ok", since=OCT)
        self.board("Closed", since=OCT, status="closed")
        out, = self.health().failing
        self.assertEqual((out.kind, out.site, out.next, out.boards, out.out_since), ("dead", "ashby", "new_address", 1,
                                                                                    DAY_AGO))
        self.assertEqual(out.companies[0][1], "Old")

    def test_out_since_is_the_last_good_read(self):
        # Errors since yesterday, but the last good read was in October: it has been out since October.
        self.board("Acme", since=DAY_AGO, good=OCT)
        self.assertEqual(self.health().failing[0].out_since, OCT)

    def test_workday_refusals_group_by_data_center(self):
        for i, wd in enumerate(["wd5", "wd5", "wd1"]):
            self.board(f"W{i}", ats="workday", token=f"t{i}.{wd}/External", error="HTTP 429 from https://x")
        self.board("Gone", ats="workday", token="g.wd5/External", error="HTTP 422 from https://x")
        got = {(o.kind, o.site): o.boards for o in self.health().failing}
        self.assertEqual(got, {("refused", "wd5.myworkdayjobs.com"): 2, ("refused", "wd1.myworkdayjobs.com"): 1,
                               ("dead", "workday"): 1})
        self.assertTrue(all(o.next in ("daily", "new_address") for o in self.health().failing))

    def test_a_careers_site_is_its_own_source_and_waits_days_between_tries(self):
        self.board("Cisco", ats="careers_site", token="careers.cisco.com", error="stopped for the day: no answer")
        self.board("Adobe", ats="careers_site", token="careers.adobe.com", error="HTTP 403")
        got = {(o.kind, o.site, o.next) for o in self.health().failing}
        self.assertEqual(got, {("stopped", "careers.cisco.com", "retry_days"),
                               ("refused", "careers.adobe.com", "retry_days")})

    def test_a_reader_switched_off_during_an_outage_is_failing_and_one_off_on_purpose_is_a_quiet_line(self):
        for i in range(3):
            self.board(f"I{i}", ats="icims", token=f"careers{i}.example.com", error="fetch failed: timeout: x",
                       since=OCT)
        s.board(self.conn, s.company(self.conn, "Never read"), ats="smartrecruiters")
        health = self.health()
        out, = health.failing
        self.assertEqual((out.kind, out.site, out.next, out.boards), ("off", "icims", "off_until_answers", 3))
        off, = health.off
        self.assertEqual((off.site, off.reason, off.boards), ("smartrecruiters", "robots.txt allows only one bot", 1))

    def test_a_site_whose_robots_says_no_is_off_on_purpose_never_failing(self):
        self.board("Sap", ats="careers_site", token="jobs.sap.com",
                   error="robots.txt on jobs.sap.com does not allow /sitemap.xml")
        self.board("Cap", ats="workday", token="c.wd1/X", error="list capped: 2000 postings")
        health = self.health()
        self.assertEqual([(o.site, o.kind, o.next) for o in health.failing], [("workday", "unreadable", "reader_fix")])
        self.assertIn(("jobs.sap.com", 1), [(o.site, o.boards) for o in health.off])

    def paused(self, until=datetime(2026, 11, 20, tzinfo=timezone.utc), gated=("wd5",)):
        base = load_crawl_config()
        gate = replace(base.workday_gate, gated=gated, enabled=until, canary_from=until)
        self.cfg = replace(self.cfg, quiet_until={"myworkdayjobs.com": until}, workday_gate=gate)

    def test_a_planned_pause_is_not_a_failure_and_keeps_its_date_and_cost(self):
        """2026-12-26: Today said Knock tries 532 refused Workday boards once a day. It sends them nothing until
        Jan 5: a pause it planned, with an end, whatever their last read said."""
        self.paused()
        company, board = self.board("Refused", ats="workday", token="a.wd5/X", error="HTTP 429 from https://x", since=OCT)
        self.fitting(company, board, "2026-10-05T00:00:00Z")
        self.board("Silent", ats="workday", token="b.wd5/X", error="HTTP 503 from https://x", since=OCT, streak=2)
        self.board("Capped", ats="workday", token="c.wd12/X", error="list capped: 2000 postings", since=OCT)
        self.board("Gone", ats="workday", token="d.wd5/X", error="HTTP 422 from https://x", since=OCT)
        self.board("Other", ats="lever", error="HTTP 429 from https://x", since=OCT)
        got = {(o.kind, o.site): (o.next, o.boards, o.until, o.fitting_per_month) for o in self.health().failing}
        self.assertEqual(got, {
            ("paused", "wd5.myworkdayjobs.com"): ("test", 2, "2026-11-20T00:00:00Z", 1),
            ("paused", "wd12.myworkdayjobs.com"): ("read_again", 1, "2026-11-20T00:00:00Z", 0),
            ("dead", "workday"): ("new_address", 1, None, 0), ("refused", "lever"): ("daily", 1, None, 0)})

    def test_a_system_its_owner_took_down_waits_for_the_owners_date_then_fails_again(self):
        """2026-12-26: iCIMS took all its sites down on Dec 17 and named the first day they can be back."""
        back = datetime(2026, 11, 12, 5, tzinfo=timezone.utc)
        self.cfg = replace(self.cfg, ats_back={"icims": back})
        company, board = self.board("I", ats="icims", token="careers.example.com", error="fetch failed: timeout: x",
                                    since=OCT)
        self.fitting(company, board, "2026-10-05T00:00:00Z")
        health = self.health()
        out, = health.failing
        self.assertEqual((out.kind, out.site, out.next, out.until, out.fitting_per_month),
                         ("paused", "icims", "vendor_back", "2026-11-12T05:00:00Z", 1))
        self.assertNotIn("icims", [o.site for o in health.off])
        after, = source_health(self.conn, "2026-11-12T05:00:00Z", self.cfg, self.daily).failing
        self.assertEqual((after.kind, after.next, after.until), ("off", "off_until_answers", "2026-11-12T05:00:00Z"))

    def test_a_system_with_a_daily_test_stays_on_hold_until_it_passes_and_each_board_until_its_first_read(self):
        """2026-12-27: iCIMS's test starts by itself on its day; a try that fails is not a new failure."""
        self.cfg = replace(self.cfg, ats_back={"icims": datetime(2026, 11, 9, 5, tzinfo=timezone.utc)},
                           ats_test={"icims": ("careers.example.com",)})
        _, board = self.board("I", ats="icims", token="careers.example.com", error="fetch failed: timeout: x", since=OCT,
                              streak=3)
        out, = self.health().failing
        self.assertEqual((out.kind, out.next), ("paused", "vendor_back"))
        passed = comeback.Comeback(last_at="2026-11-10T14:00:00Z", passed_at="2026-11-10T14:00:00Z")
        comeback._save(self.conn, "icims", passed)
        health = self.health()
        out, = health.failing
        self.assertEqual((out.kind, out.next, out.until), ("paused", "read_again", None))
        self.assertNotIn("icims", [o.site for o in health.off])
        late, = source_health(self.conn, "2026-11-12T14:00:00Z", self.cfg, self.daily).failing
        self.assertEqual(late.kind, "stopped")  # two days on and never read: a failure
        self.conn.execute("UPDATE board SET last_read_at = '2026-11-10T14:30:00Z' WHERE board_id = ?", (board,))
        again, = self.health().failing
        self.assertEqual(again.kind, "stopped")  # its first read failed again

    def test_a_board_whose_company_is_read_somewhere_else_costs_nothing(self):
        """2026-12-26: 66 of the 384 jobs a month under Workday came in from the companies' own careers sites."""
        def other(company, ats, token, jobs, good=HOURS_AGO, read="ok"):
            at = s.board(self.conn, company, ats=ats, token=token, last_read=read, error_streak=int(read == "error"),
                         last_read_at=HOURS_AGO)
            self.conn.execute("UPDATE board SET last_good_read_at = ? WHERE board_id = ?", (good, at))
            for _ in range(jobs):
                s.posting(self.conn, company, board_id=at, first_seen_at=OCT)

        def cost(name, **sibling):
            company, board = self.board(name, ats="workday", token=f"{name.lower()}.wd5/X",
                                        error="HTTP 429 from https://x", since=OCT)
            for _ in range(8):
                self.fitting(company, board, "2026-10-05T00:00:00Z")
            if sibling:
                other(company, **sibling)
            got = sum(o.fitting_per_month for o in self.health().failing)
            self.conn.execute("UPDATE board SET active = 0")
            return got

        self.assertEqual(cost("Alone"), 8)
        self.assertEqual(cost("Read", ats="eightfold", token="read", jobs=2), 0)
        self.assertEqual(cost("Tiny", ats="bamboohr", token="tiny", jobs=1), 8)
        self.assertEqual(cost("Stale", ats="eightfold", token="stale", jobs=8, good=OCT), 8)
        self.assertEqual(cost("Failed", ats="eightfold", token="failed", jobs=8, read="error"), 8)
        self.assertEqual(cost("Same", ats="workday", token="same.wd12/Campus", jobs=8), 8)

    def test_after_the_quiet_days_a_gated_data_center_stays_paused_until_its_test_ends(self):
        self.paused(until=datetime(2026, 11, 1, tzinfo=timezone.utc))
        self.board("Gated", ats="workday", token="a.wd5/X", error="HTTP 429 from https://x", since=OCT)
        self.board("Free", ats="workday", token="b.wd12/X", error="HTTP 429 from https://x", since=OCT)
        kinds = lambda: {o.site: (o.kind, o.until) for o in self.health().failing}
        self.assertEqual(kinds(), {"wd5.myworkdayjobs.com": ("paused", None), "wd12.myworkdayjobs.com": ("refused", None)})
        for phase, kind in (("open", "refused"), ("given_up", "refused")):
            self.conn.execute("INSERT INTO pipeline_meta(key, value) VALUES ('workday_gate', ?) "
                              "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (json.dumps({"wd5": {"phase": phase}}),))
            self.assertEqual(kinds()["wd5.myworkdayjobs.com"][0], kind, phase)

    def open_gate(self, opened="2026-11-09T01:00:00Z"):
        self.paused(until=datetime(2026, 11, 6, tzinfo=timezone.utc))
        self.conn.execute("INSERT INTO pipeline_meta(key, value) VALUES ('workday_gate', ?)",
                          (json.dumps({"wd5": {"phase": "open", "opened_at": opened}}),))

    def test_once_the_test_passes_a_board_stays_on_hold_until_the_sweep_has_read_it(self):
        self.open_gate(opened="2026-11-10T05:00:00Z")  # HOURS_AGO, each board's last read, is before it opened
        self.board("Waits", ats="workday", token="a.wd5/External", error="HTTP 429 from https://x")
        _, read = self.board("Read since", ats="workday", token="b.wd5/External", error="HTTP 429 from https://x")
        self.conn.execute("UPDATE board SET last_read_at = '2026-11-10T06:00:00Z' WHERE board_id = ?", (read,))
        got = {(o.kind, o.next, o.until): [n for _, n in o.companies] for o in self.health().failing}
        self.assertEqual(got, {("paused", "test", None): ["Waits"], ("refused", "daily", None): ["Read since"]})

    def test_a_board_the_sweep_never_reached_in_its_own_time_is_a_failure_again(self):
        self.open_gate(opened="2026-10-01T00:00:00Z")
        self.board("Missed", ats="workday", token="a.wd5/External", error="HTTP 429 from https://x")
        self.conn.execute("UPDATE board SET last_read_at = '2026-09-30T00:00:00Z'")
        self.assertEqual(self.health().failing[0].kind, "refused")

    def test_other_workday_boards_stay_on_hold_for_the_day_their_first_read_takes(self):
        self.paused(until=datetime(2026, 11, 10, 5, tzinfo=timezone.utc))
        self.board("Other", ats="workday", token="a.wd12/External", error="HTTP 429 from https://x")
        out, = self.health().failing
        self.assertEqual((out.kind, out.next, out.until), ("paused", "read_again", None))
        self.paused(until=datetime(2026, 11, 8, tzinfo=timezone.utc))
        self.conn.execute("UPDATE board SET last_read_at = '2026-11-07T00:00:00Z'")
        self.assertEqual(self.health().failing[0].kind, "refused")

    def test_the_next_try_is_the_soonest_one_the_scheduler_has(self):
        for name, at in (("One", "2026-11-11T09:00:00Z"), ("Two", "2026-11-11T07:00:00Z")):
            _, b = self.board(name, ats="oracle_orc", token=f"{name}/CX", error="HTTP 503 from https://x", streak=3)
            self.conn.execute("UPDATE board SET next_read_at = ? WHERE board_id = ?", (at, b))
        self.assertEqual(self.health().failing[0].next_try_at, "2026-11-11T07:00:00Z")
        self.conn.execute("UPDATE board SET next_read_at = '2026-11-10T09:00:00Z'")
        self.assertEqual(self.health().failing[0].next_try_at, NOW)  # overdue is due now

    def test_a_daily_readers_next_try_is_its_own(self):
        _, b = self.board("Cisco", ats="careers_site", token="careers.cisco.com", error="stopped for the day: no answer")
        self.conn.execute(
            "INSERT INTO source_read(board_id, reader, stop_key, last_try_at, out_at, fails, next_try_at, last_error) "
            "VALUES (?, 'careers_site', 'careers.cisco.com', ?, ?, 2, '2026-11-11T03:00:00Z', 'x')", (b, HOURS_AGO, HOURS_AGO))
        self.assertEqual(self.health().failing[0].next_try_at, "2026-11-11T03:00:00Z")
        self.conn.execute("INSERT INTO source_stop(reader, stop_key, began_at, ends_at, why) VALUES "
                          "('careers_site', 'careers.cisco.com', ?, '2026-11-11T05:00:00Z', 'x')", (HOURS_AGO,))
        self.assertEqual(self.health().failing[0].next_try_at, "2026-11-11T05:00:00Z")

    def test_what_knock_does_not_try_has_no_next_try(self):
        self.board("I", ats="icims", token="careers.example.com", error="fetch failed: timeout: x", since=OCT)
        self.paused()
        self.board("W", ats="workday", token="a.wd5/External", error="HTTP 429 from https://x")
        self.assertEqual({o.next_try_at for o in self.health().failing}, {None})

    def test_one_job_on_two_boards_of_a_source_counts_once(self):
        """JPMorgan's 12 fitting jobs sit on two Oracle sites of one host and counted as 24 (2026-12-26)."""
        for i, site in enumerate(("CX", "CX_1001")):
            company, board = self.board(f"JPM{i}", ats="oracle_orc", token=f"jpmc.fa.oraclecloud.com/{site}",
                                        error="HTTP 404 from https://x", since=OCT, streak=2)
            for job in ("210", "211"):
                posting = s.posting(self.conn, company, board_id=board, first_seen_at="2026-10-05T00:00:00Z")
                self.conn.execute("UPDATE posting SET list_at = '2026-10-05T00:00:00Z', title = 'Software Engineer', "
                                  "source_key = ? WHERE posting_id = ?",
                                  (f"oracle_orc:jpmc.fa.oraclecloud.com/{site}:{job}", posting))
                s.decision(self.conn, posting)
        with mock.patch.dict(recheck.READER_CHANGED, clear=True):
            out, = self.health().failing
        self.assertEqual((out.boards, out.fitting_per_month), (2, 2))

    def test_a_careers_site_awaiting_its_re_check_is_not_out(self):
        self.board("Sky", ats="careers_site", token="careers.acme.com", error="not a sitemap", since=OCT)
        with mock.patch.dict(recheck.READER_CHANGED, {"careers_site": NOW}):
            self.assertEqual(self.health().failing, [])

    def test_a_job_freehire_brought_is_not_one_the_board_listed(self):
        company, board = self.board("Acme", since=OCT)
        self.fitting(company, board, "2026-10-01T00:00:00Z")
        brought = self.fitting(company, board, "2026-10-02T00:00:00Z")
        self.conn.execute("INSERT INTO freehire_job(posting_id, slug, added_at, checked_at) VALUES (?, 's', ?, ?)",
                          (brought, s.T0, s.T0))
        self.assertEqual([o.fitting_per_month for o in self.health().failing], [1])

    def brought(self, company, board, at="2026-11-01T00:00:00Z", *, added="2026-11-09T00:00:00Z", **decision):
        """A fitting job freehire.me brought for a board that is out."""
        posting = self.fitting(company, board, at, **decision)
        self.conn.execute("UPDATE posting SET first_seen_at = ?, last_seen_at = ? WHERE posting_id = ?",
                          (added, added, posting))
        self.conn.execute("INSERT INTO freehire_job(posting_id, slug, added_at, checked_at) VALUES (?, ?, ?, ?)",
                          (posting, f"job-{posting}", added, added))
        return posting

    def costs(self):
        return {o.site: o.fitting_per_month for o in self.health().failing}

    def test_the_jobs_freehire_brings_for_a_board_come_off_what_it_hides(self):
        """2026-12-27, his yes: those jobs are in Knock, so they are not hidden. Board by board, never below zero, so
        one board's extra jobs never hide what another still costs. A board on hold and a failing one alike."""
        self.cfg = replace(self.cfg, ats_back={"icims": datetime(2026, 11, 12, 5, tzinfo=timezone.utc)})
        held, b1 = self.board("Held", ats="icims", token="careers.held.com", error="fetch failed: timeout: x", since=OCT)
        more, b2 = self.board("More", ats="icims", token="careers.more.com", error="fetch failed: timeout: x", since=OCT)
        failing, b3 = self.board("Failing", ats="lever", since=OCT)
        for company, board, listed in ((held, b1, 3), (more, b2, 1), (failing, b3, 2)):
            for day in range(1, listed + 1):
                self.fitting(company, board, f"2026-10-0{day}T00:00:00Z")
        self.assertEqual(self.costs(), {"icims": 4, "lever": 2})
        self.brought(held, b1)
        self.brought(failing, b3)
        self.assertEqual(self.costs(), {"icims": 3, "lever": 1})
        for _ in range(3):
            self.brought(more, b2)  # three for a board that hid one
        self.assertEqual(self.costs(), {"icims": 2, "lever": 1})

    def test_only_a_fitting_open_recent_job_that_is_still_freehires_comes_off(self):
        company, board = self.board("Acme", since=OCT)
        for day in range(1, 7):
            self.fitting(company, board, f"2026-10-0{day}T00:00:00Z")
        self.brought(company, board, level_tier="senior", level_ok=0, level_state="reject")
        self.brought(company, board, us="no")
        self.brought(company, board, "2026-10-10T00:00:00Z")  # listed more than 30 days ago
        gone = self.brought(company, board)
        self.conn.execute("UPDATE posting SET closed_at = ?, close_reason = 'gone_from_board' WHERE posting_id = ?",
                          (HOURS_AGO, gone))
        taken = self.brought(company, board)  # its own board has listed it since: no longer freehire's
        self.conn.execute("UPDATE posting SET last_seen_at = ? WHERE posting_id = ?", (HOURS_AGO, taken))
        self.assertEqual(self.costs(), {"ashby": 6})
        self.brought(company, board)
        self.assertEqual(self.costs(), {"ashby": 5})

    def test_a_job_two_boards_list_comes_off_once(self):
        """One job on two boards of a source counts once, so what freehire brings for each never takes two off."""
        company, b1 = self.board("Acme", token="one", since=OCT)
        b2 = s.board(self.conn, company, ats="ashby", token="two", last_read="error", error_streak=1,
                     last_read_at=HOURS_AGO)
        self.conn.execute("UPDATE board SET last_error = 'HTTP 404 from https://x', streak_since = ? WHERE board_id = ?",
                          (OCT, b2))
        for board, token in ((b1, "one"), (b2, "two")):
            for n in (1, 2):
                job = self.fitting(company, board, f"2026-10-0{n}T00:00:00Z")
                self.conn.execute("UPDATE posting SET source_key = ? WHERE posting_id = ?", (f"ashby:{token}:{n}", job))
        self.assertEqual(self.costs(), {"ashby": 2})
        self.brought(company, b1)
        self.brought(company, b2)
        self.assertEqual(self.costs(), {"ashby": 1})

    def test_cost_is_the_fitting_postings_of_the_month_before_it_went_out_and_the_costliest_comes_first(self):
        cheap, b1 = self.board("Cheap", since=OCT)
        dear, b2 = self.board("Dear", ats="lever", error="HTTP 404", since=OCT)
        self.fitting(cheap, b1, "2026-10-01T00:00:00Z")
        for day in ("2026-09-25", "2026-10-05", "2026-10-19"):
            self.fitting(dear, b2, f"{day}T00:00:00Z")
        self.fitting(dear, b2, "2026-09-10T00:00:00Z")  # more than 30 days before: not counted
        self.fitting(dear, b2, "2026-10-21T00:00:00Z")  # after it went out (an import): not counted
        self.fitting(dear, b2, "2026-10-02T00:00:00Z", level_tier="senior", level_ok=0, level_state="reject")
        self.fitting(dear, b2, "2026-10-03T00:00:00Z", us="no")
        self.fitting(dear, b2, "2026-10-04T00:00:00Z", level_tier="not_stated", level_ok=0, level_state="uncertain",
                     us="unknown")  # level not stated and US not known: not counted
        self.fitting(dear, b2, "2026-10-06T00:00:00Z", level_tier="not_stated", level_ok=0, level_state="uncertain")
        got = [(o.site, o.fitting_per_month) for o in self.health().failing]
        self.assertEqual(got, [("lever", 4), ("ashby", 1)])

    def test_a_lone_failure_to_answer_after_a_good_read_is_not_out_until_it_fails_again(self):
        """2026-12-22: twelve boards read every few days failed once, seven of them in the same second on a DNS
        error. Their last good read was days old, so they counted as out; nothing said they were broken."""
        dns = "fetch failed: network: https://api.lever.co/v0/postings/acme?mode=json: <urlopen error [Errno 8] x>"
        self.board("Blip", ats="lever", error=dns, since=HOURS_AGO, good=OCT)
        self.board("Slow", ats="greenhouse", error="fetch failed: timeout: https://x", since=HOURS_AGO, good=OCT)
        self.board("Bad gateway", ats="lever", error="HTTP 502 from https://x", since=HOURS_AGO, good=OCT)
        self.assertEqual(self.health().failing, [])
        self.board("Again", ats="lever", error=dns, since=HOURS_AGO, good=OCT, streak=2)
        self.board("Gone", ats="lever", error="HTTP 404 from https://x", since=HOURS_AGO, good=OCT)  # not a blip
        got = {(o.kind, o.boards) for o in self.health().failing}
        self.assertEqual(got, {("stopped", 1), ("dead", 1)})

    def test_a_daily_readers_lone_failure_still_counts(self):
        self.board("Cisco", ats="careers_site", token="careers.cisco.com", error="stopped for the day: no answer",
                   good=OCT)
        self.assertEqual([o.site for o in self.health().failing], ["careers.cisco.com"])

    def test_out_since_and_failing_since_read_apart(self):
        self.board("Weekly", ats="lever", error="HTTP 404", since=HOURS_AGO, good=OCT)
        self.board("Daily", ats="lever", error="HTTP 404", since=DAY_AGO, good=DAY_AGO)
        out, = self.health().failing
        self.assertEqual((out.out_since, out.failing_since, out.boards), (OCT, DAY_AGO, 2))

    def test_a_board_awaiting_its_re_check_after_a_reader_change_is_not_out(self):
        """Seven Teamtailor boards on their own domains failed before the reader learned custom hosts: the error came
        from a reader that is gone, so no item is raised until the current reader has read them."""
        token_error = "'careers.onpay.com' is not a valid teamtailor token"
        with mock.patch.dict(recheck.READER_CHANGED, {"teamtailor": NOW}):
            self.board("OnPay", ats="teamtailor", token="careers.onpay.com", error=token_error, since=OCT)
            self.assertEqual(self.health().failing, [])
        with mock.patch.dict(recheck.READER_CHANGED, {"teamtailor": OCT}):  # read again since: counted as it is
            got, = self.health().failing
            self.assertEqual((got.kind, got.ats), ("dead", "teamtailor"))

    def test_a_board_awaiting_its_re_check_on_a_reader_switched_off_still_counts(self):
        with mock.patch.dict(recheck.READER_CHANGED, {"icims": NOW}):
            self.board("Jibe", ats="icims", token="careers.acme.com", error="fetch failed: timeout: x", since=OCT)
            got, = self.health().failing
            self.assertEqual((got.kind, got.site), ("off", "icims"))

    def test_reading_writes_nothing(self):
        company, board = self.board("Acme", since=OCT)
        self.fitting(company, board, "2026-10-01T00:00:00Z")
        before = self.conn.total_changes
        self.health()
        self.assertEqual(self.conn.total_changes, before)


class JobSourcesRoute(ApiCase):
    def test_the_route_answers_the_view_and_writes_nothing(self):
        company = s.company(self.conn, "Acme")
        board = s.board(self.conn, company, ats="ashby", last_read="error", error_streak=3, last_read_at=NOW)
        self.conn.execute("UPDATE board SET last_error = 'HTTP 404 from https://x' WHERE board_id = ?", (board,))
        self.changed()
        before = self.conn.total_changes
        res = self.get("/api/health/job-sources")
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual((body["asOf"], body["windowDays"]), (NOW, 30))
        self.assertEqual(body["failing"], [{
            "kind": "dead", "ats": "ashby", "site": "ashby", "next": "new_address", "boards": 1, "until": None,
            "nextTryAt": NOW,
            "outSince": s.T0, "failingSince": s.T0, "fittingPerMonth": 0, "companies": [{"companyId": company, "company": "Acme"}]}])
        self.assertEqual({o["site"] for o in body["off"]}, set(load_crawl_config().ats_off))
        self.assertEqual(body["comebacks"], [{
            "ats": "icims", "state": "waiting", "nextAt": "2026-12-29T05:00:00Z", "lastAt": None,
            "names": ["careers.amd.com", "careers.garmin.com"], "failed": [], "backBy": None}])
        self.assertEqual(self.conn.total_changes, before)

    def test_the_route_shows_each_gated_workday_data_center(self):
        # NOW is Nov 2026: before the canary's first day, so each one is closed until it starts (job plan step 3).
        company = s.company(self.conn, "NVIDIA")
        s.board(self.conn, company, ats="workday", token="nvidia.wd5/NVIDIAExternalCareerSite")
        self.changed()
        gates = self.get("/api/health/job-sources").json()["gates"]
        self.assertEqual([g["dc"] for g in gates], ["wd5", "wd1", "wd3", "wd103", "wd115"])
        self.assertEqual(gates[0], {"dc": "wd5", "state": "closed", "goodDays": 0, "canaryDays": 3,
                                    "until": "2027-01-06T00:00:00Z", "boards": 1, "tierA": 0, "requestsWeek": 0,
                                    "lastAt": None, "lastGood": None, "nextAt": "2027-01-06T00:00:00Z",
                                    "jobsAt": "2027-01-06T01:00:00Z", "opensAt": "2027-01-08T01:00:00Z",
                                    "givesUpAt": None})


if __name__ == "__main__":
    unittest.main()
