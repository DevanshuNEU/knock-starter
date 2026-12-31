"""Jobs from freehire.me for the boards Knock cannot read right now. Every request goes to a fake client."""
import dataclasses
import json
import unittest
import urllib.parse
from unittest import mock

from outreach.crawl.base import JobRef, ReadResult, Validators
from outreach.crawl.boardstate import load_board
from outreach.crawl.cadence import add_seconds
from outreach.crawl.config import load_crawl_config
from outreach.crawl.ingest import read_board
from outreach.net import FetchError
from outreach.rules import RulesetNotCurrent
from outreach.sources.freehire import FreehireError
from outreach.sources.freehire_jobs import STATE_KEY, fill, load_fill_config, read_lead, waiting_boards
from outreach.store import start_job
from tests.fakes import FakeClient, json_response, status_response
from tests.storetest import fresh_store, seed_board, seed_company, seed_posting

NOW = "2026-12-27T12:00:00Z"
AFTER_QUIET = "2027-01-08T12:00:00Z"
CFG = load_crawl_config()
FILL = load_fill_config()
BODY = "<p>" + "We build payment systems in Java and Go. You will design, write and run services. " * 6 + "</p>"
WD = "mastercard.wd1.myworkdayjobs.com/CorporateCareers"


def row(source="workday", external_id=f"{WD}:/job/New-York/Software-Engineer_R-20481", title="Software Engineer",
        slug="swe-1", location="New York, NY", seen="2026-12-27T03:00:00Z", **over):
    return {"source": source, "external_id": external_id, "title": title, "public_slug": slug, "location": location,
            "countries": ["us"], "description": BODY, "posted_at": "2026-12-26T00:00:00Z",
            "created_at": "2026-12-26T02:00:00Z", "last_seen_at": seen, "closed_at": None, "url": "", **over}


def ref(native, title, location, url="https://x"):
    """A job as the board's own list gives it."""
    return JobRef(native, title, url, location, "US", None, None)


def page(*rows, total=None, **meta):
    return json_response({"data": list(rows), "meta": {"total": len(rows) if total is None else total, **meta}})


class Api:
    """freehire.me as a client: a list of pages per source, given to its first category, and one answer per slug."""

    def __init__(self, workday=(), jibe=(), jobs=None):
        self.pages = {"workday": list(workday), "jibe": list(jibe)}
        self.jobs, self.requests = jobs or {}, []

    def get(self, url, *_, **__):
        self.requests.append(url)
        parts = urllib.parse.urlsplit(url)
        assert parts.hostname == "freehire.me", url
        assert "/go/" not in parts.path, url
        if parts.path.endswith("/agent/jobs/search"):
            q = urllib.parse.parse_qs(parts.query)
            source, first = q["source"][0], q["category"][0] == FILL.categories[0]
            answer = self.pages[source].pop(0) if first and self.pages[source] else page()
        else:
            answer = self.jobs[parts.path.rsplit("/", 1)[-1]]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def queries(self):
        return [dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(u).query)) for u in self.requests
                if "agent/jobs/search" in u]


class Case(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_store()
        self.company = seed_company(self.conn, "Mastercard")
        self.board = seed_board(self.conn, self.company, "workday", "mastercard.wd1/CorporateCareers")
        self.slept = []

    def fill(self, api, now=NOW, **kw):
        return fill(self.conn, api, now_fn=lambda: now, sleep=self.slept.append, **kw)

    def postings(self, where="1=1"):
        return self.conn.execute(f"SELECT * FROM posting WHERE {where} ORDER BY posting_id").fetchall()

    def set_board(self, board_id, **cols):
        sets = ", ".join(f"{col} = ?" for col in cols)
        self.conn.execute(f"UPDATE board SET {sets} WHERE board_id = ?", (*cols.values(), board_id))

    def fail_board(self, board_id, error):
        self.set_board(board_id, last_read="error", last_read_at=NOW, last_error=error, error_streak=1,
                       streak_since=NOW)

    def read_by_board(self, jobs, now, partial=False, board=None):
        """The board's own good read, through the crawler's `read_board`."""
        class Adapter:
            ats = "workday"

            def list(self, token, validators):
                return ReadResult("ok", tuple(jobs), Validators(), partial=partial)

            def body(self, token, job):
                return None
        run = start_job(self.conn, "crawl")
        board = board or self.board
        return read_board(self.conn, load_board(self.conn, board), Adapter(), run_id=run, now=now, cfg=CFG)


class WaitingBoardsTest(Case):
    def waiting(self, now=NOW):
        return set(waiting_boards(self.conn, now, CFG).values())

    def test_a_quiet_workday_board_waits_and_other_systems_do_not(self):
        seed_board(self.conn, self.company, "greenhouse", "mc")
        self.assertEqual(self.waiting(), {self.board})

    def test_a_gated_data_center_waits_after_the_quiet_until_the_sweep_has_read_the_board(self):
        self.assertEqual(self.waiting(AFTER_QUIET), {self.board})
        self.conn.execute("INSERT INTO pipeline_meta (key, value) VALUES ('workday_gate', ?)", (json.dumps(
            {"wd1": {"phase": "open", "opened_at": "2027-01-08T00:00:00Z"}}),))
        self.assertEqual(self.waiting(AFTER_QUIET), {self.board})
        self.set_board(self.board, last_read="ok", last_read_at="2027-01-08T06:00:00Z", streak_since=NOW)
        self.assertEqual(self.waiting(AFTER_QUIET), set())

    def test_an_ungated_workday_board_waits_after_the_quiet_only_when_refused(self):
        other = seed_board(self.conn, self.company, "workday", "acme.wd12/Jobs")
        self.assertIn(other, self.waiting())
        self.assertNotIn(other, self.waiting(AFTER_QUIET))
        self.fail_board(other, "HTTP 429 from the list")
        self.assertIn(other, self.waiting(AFTER_QUIET))

    def test_icims_waits_while_its_reader_is_off(self):
        icims = seed_board(self.conn, self.company, "icims", "careers.amd.com")
        self.assertIn(icims, self.waiting())

    def test_icims_waits_only_while_failing_once_its_reader_is_on(self):
        icims = seed_board(self.conn, self.company, "icims", "careers.amd.com")
        on = dataclasses.replace(CFG, ats_off={k: v for k, v in dict(CFG.ats_off).items() if k != "icims"})
        self.assertNotIn(icims, waiting_boards(self.conn, NOW, on).values())
        self.fail_board(icims, "timed out")
        self.assertIn(icims, waiting_boards(self.conn, NOW, on).values())

    def test_an_inactive_board_and_a_closed_company_do_not_wait(self):
        self.set_board(self.board, active=0)
        self.assertEqual(self.waiting(), set())
        self.set_board(self.board, active=1)
        self.conn.execute("UPDATE company SET status = 'closed', close_reason = 'other' WHERE company_id = ?", (self.company,))
        self.assertEqual(self.waiting(), set())

    def test_a_company_read_well_on_another_system_does_not_wait(self):
        other = seed_board(self.conn, self.company, "greenhouse", "mc")
        self.set_board(other, last_read="ok", last_read_at=NOW, last_good_read_at=NOW, streak_since=NOW)
        self.conn.execute("INSERT INTO posting(company_id, board_id, source_key, title, first_seen_at, last_seen_at) "
                          "VALUES (?, ?, 'greenhouse:mc:1', 'Engineer', ?, ?)", (self.company, other, NOW, NOW))
        self.assertEqual(self.waiting(), set())


class LeadTest(unittest.TestCase):
    BOARDS = {("workday", "mastercard.wd1/corporatecareers"): 7, ("icims", "careers.amd.com"): 8}

    def lead(self, **over):
        return read_lead(row(**over), self.BOARDS, FILL)

    def test_a_workday_job_gets_the_boards_own_key_and_the_employers_link(self):
        lead = self.lead()
        self.assertEqual((lead.board_id, lead.slug, lead.seen_at), (7, "swe-1", "2026-12-27T03:00:00Z"))
        self.assertEqual(lead.job.native_id, "/job/New-York/Software-Engineer_R-20481")
        self.assertEqual(lead.job.url, f"https://{WD}/job/New-York/Software-Engineer_R-20481")
        self.assertEqual((lead.job.country, lead.job.posted_on, lead.job.posted_at), ("US", "2026-12-26", None))
        self.assertIn("payment systems", lead.job.body)

    def test_an_icims_job_gets_its_id_link_and_time(self):
        lead = self.lead(source="jibe", external_id="careers.amd.com:4411")
        self.assertEqual((lead.board_id, lead.job.native_id), (8, "4411"))
        self.assertEqual(lead.job.url, "https://careers.amd.com/jobs/4411?icims=1&lang=en-us")
        self.assertEqual(lead.job.posted_at, "2026-12-26T00:00:00Z")

    def test_the_older_of_the_two_dates_counts(self):
        self.assertEqual(self.lead(created_at="2026-12-20T02:00:00Z").job.posted_on, "2026-12-20")

    def test_the_board_is_found_whatever_the_letter_case(self):
        self.assertEqual(self.lead(external_id="Mastercard.wd1.myworkdayjobs.com/corporatecareers:/job/A/B_R-20481").board_id, 7)

    def test_a_stub_description_is_not_a_body(self):
        self.assertIsNone(self.lead(description="Apply now.").job.body)
        self.assertIsNone(self.lead(description=None).job.body)

    def test_what_is_not_a_lead(self):
        for over in ({"closed_at": NOW}, {"title": " "}, {"public_slug": None}, {"external_id": "nocolon"},
                     {"external_id": None}, {"external_id": f"{WD}:job/x"}, {"source": "greenhouse"},
                     {"external_id": "other.wd1.myworkdayjobs.com/X:/job/A/B_R-20481"},
                     {"source": "jibe", "external_id": "careers.amd.com:44/../11"}):
            with self.subTest(over):
                self.assertIsNone(self.lead(**over))


class RequestTest(Case):
    def test_the_search_asks_for_open_us_engineering_jobs_with_the_text_and_nothing_about_him(self):
        api = Api(workday=[page(row())])
        self.fill(api)
        q = api.queries()[0]
        self.assertEqual((q["countries"], q["source"], q["open_within_days"], q["limit"], q["offset"]),
                         ("us", "workday", "30", "100", "0"))
        self.assertEqual([q["category"] for q in api.queries()], list(FILL.categories))
        self.assertEqual(set(q), {"countries", "category", "source", "open_within_days", "sort", "order", "limit",
                                  "offset", "description_format"})

    def test_a_system_with_no_waiting_board_is_not_asked_for(self):
        api = Api()
        self.fill(api)
        self.assertEqual({q["source"] for q in api.queries()}, {"workday"})

    def test_nothing_is_asked_when_no_board_waits(self):
        self.set_board(self.board, active=0)
        api = Api()
        self.fill(api)
        self.assertEqual(api.requests, [])

    def test_pages_are_spaced(self):
        rows = [row(slug=f"s{i}", external_id=f"{WD}:/job/A/T_R-1{i:05}", title=f"Software Engineer {i}")
                for i in range(101)]
        api = Api(workday=[page(*rows[:100], total=101), page(rows[100], total=101)])
        report = self.fill(api)
        self.assertEqual((report.listed, report.new), (101, 101))
        self.assertEqual([q["offset"] for q in api.queries()][:3], ["0", "100", "0"])
        self.assertEqual(self.slept, [FILL.interval_s] * (len(api.requests) - 1))

    def test_a_page_a_few_rows_short_does_not_end_the_list(self):
        rows = [row(slug=f"s{i}", external_id=f"{WD}:/job/A/T_R-1{i:05}", title=f"Software Engineer {i}")
                for i in range(101)]
        api = Api(workday=[page(*rows[:95], total=101), page(rows[100], total=101)])
        self.assertEqual(self.fill(api).listed, 96)

    def test_a_list_longer_than_the_pages_allowed_ends_the_pass(self):
        with self.assertRaises(FreehireError):
            self.fill(Api(workday=[page(row(), total=500)]), cfg=dataclasses.replace(FILL, max_pages=1))
        self.assertEqual(self.postings(), [])

    def test_a_page_with_no_answer_is_asked_once_more_then_the_pass_ends_with_nothing_written(self):
        api = Api(workday=[status_response(502), page(row())])
        self.assertEqual(self.fill(api).new, 1)
        full = [row(slug=f"s{i}", external_id=f"{WD}:/job/A/T_R-9{i:05}") for i in range(100)]
        api = Api(workday=[page(*full, total=300), FetchError("timeout", "slow"), FetchError("timeout", "slow")])
        with self.assertRaises(FreehireError):
            self.fill(api)
        self.assertEqual(len(self.postings()), 1)

    def test_a_refusal_is_not_asked_again(self):
        api = Api(workday=[status_response(429)])
        with self.assertRaises(FreehireError):
            self.fill(api)
        self.assertEqual(len(api.requests), 1)

    def test_an_ignored_filter_or_a_missing_list_ends_the_pass(self):
        for bad in (page(row(), ignored_params=["source"]), page(row(), ignored_values={"category": ["qa"]}),
                    json_response({"meta": {}}), json_response([])):
            with self.subTest(bad.body[:60]), self.assertRaises(FreehireError):
                self.fill(Api(workday=[bad]))
        self.assertEqual(self.postings(), [])

    def test_the_config_refuses_another_host_and_paging_past_the_cap(self):
        for over in ({"search_url": "https://example.com/x"}, {"job_url": "https://x.wd1.myworkdayjobs.com/"},
                     {"max_pages": 35}, {"interval_s": 0}):
            with self.subTest(over), self.assertRaises(ValueError):
                dataclasses.replace(FILL, **over)


class WindowTest(Case):
    def days(self, now):
        api = Api()
        self.fill(api, now=now)
        return api.queries()[0]["open_within_days"]

    def test_a_full_window_first_and_weekly_and_a_short_one_between(self):
        self.assertEqual(self.days(NOW), "30")
        self.assertEqual(self.days(add_seconds(NOW, 86400)), "3")
        self.assertEqual(self.days(add_seconds(NOW, 4 * 86400)), "5")
        self.assertEqual(self.days(add_seconds(NOW, 7 * 86400)), "30")
        self.assertEqual(self.days(add_seconds(NOW, 8 * 86400)), "3")

    def test_a_failed_pass_does_not_count(self):
        with self.assertRaises(FreehireError):
            self.fill(Api(workday=[status_response(403)]))
        self.assertIsNone(self.conn.execute("SELECT 1 FROM pipeline_meta WHERE key = ?", (STATE_KEY,)).fetchone())
        self.assertEqual(self.days(add_seconds(NOW, 86400)), "30")


class StoreTest(Case):
    def test_a_new_job_is_stored_on_its_board_with_its_text_source_and_decision(self):
        report = self.fill(Api(workday=[page(row())]))
        self.assertEqual((report.new, report.companies), (1, {"Mastercard": 1}))
        p, = self.postings()
        self.assertEqual((p["board_id"], p["source_key"], p["country"], p["posted_on"], p["closed_at"]), (
            self.board, "workday:mastercard.wd1/CorporateCareers:/job/New-York/Software-Engineer_R-20481", "US",
            "2026-12-26", None))
        self.assertIn("payment systems", self.conn.execute("SELECT body FROM posting_body").fetchone()[0])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM current_decision").fetchone()[0], 1)
        f = self.conn.execute("SELECT * FROM freehire_job").fetchone()
        self.assertEqual(tuple(f), (p["posting_id"], "swe-1", NOW, "2026-12-27T03:00:00Z", NOW))

    def test_a_pass_during_a_ruleset_change_stores_and_the_next_one_decides(self):
        with mock.patch("outreach.sources.freehire_jobs.decide_postings", side_effect=RulesetNotCurrent("rebuild")):
            self.assertEqual(self.fill(Api(workday=[page(row())])).new, 1)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM current_decision").fetchone()[0], 0)
        self.fill(Api())
        self.assertEqual(self.conn.execute("SELECT count(*) FROM current_decision").fetchone()[0], 1)

    def test_a_stub_is_stored_without_text(self):
        report = self.fill(Api(workday=[page(row(description="Apply"))]))
        self.assertEqual((report.new, report.stubs), (1, 1))
        self.assertIsNone(self.conn.execute("SELECT 1 FROM posting_body").fetchone())

    def test_a_second_pass_adds_nothing_and_moves_when_it_was_seen(self):
        self.fill(Api(workday=[page(row())]))
        later = add_seconds(NOW, 86400)
        report = self.fill(Api(workday=[page(row(seen="2026-12-28T03:00:00Z"))]), now=later)
        self.assertEqual((report.new, report.known), (0, 1))
        self.assertEqual(tuple(self.conn.execute("SELECT added_at, seen_at, checked_at FROM freehire_job").fetchone()),
                         (NOW, "2026-12-28T03:00:00Z", later))

    def test_a_job_shown_with_no_seen_time_keeps_the_last_one(self):
        self.fill(Api(workday=[page(row())]))
        self.fill(Api(workday=[page(row(seen=None))]), now=add_seconds(NOW, 86400))
        self.assertEqual(self.conn.execute("SELECT seen_at FROM freehire_job").fetchone()[0], "2026-12-27T03:00:00Z")

    def test_a_job_the_board_already_has_is_not_added(self):
        self.read_by_board([ref("/job/New-York/Software-Engineer_R-20481", "Software Engineer", "New York")],
                           "2026-12-01T00:00:00Z")
        report = self.fill(Api(workday=[page(row())]))
        self.assertEqual((report.new, report.known, len(self.postings())), (0, 1, 1))
        self.assertIsNone(self.conn.execute("SELECT 1 FROM freehire_job").fetchone())

    def test_the_same_requisition_under_another_address_is_not_added(self):
        self.read_by_board([ref("/job/NYC/Engineer-Software_R-20481-2", "Engineer, Software", "NYC")],
                           "2026-12-01T00:00:00Z")
        self.assertEqual(self.fill(Api(workday=[page(row())])).known, 1)

    def test_year_and_number_ids_are_two_jobs(self):
        rows = [row(slug=f"s{n}", title=f"Engineer {n}", external_id=f"{WD}:/job/A/Engineer_2026-{n}") for n in (12, 13)]
        self.assertEqual(self.fill(Api(workday=[page(*rows)])).new, 2)

    def test_the_same_title_and_place_at_the_company_is_not_added(self):
        seed_posting(self.conn, self.company, "Software  engineer", location="New York; Remote")
        report = self.fill(Api(workday=[page(row())]))
        self.assertEqual((report.new, report.elsewhere), (0, 1))

    def test_another_requisition_with_the_same_title_and_place_on_the_board_is_added(self):
        self.read_by_board([ref("/job/New-York/Software-Engineer_R-20399", "Software Engineer", "New York, NY")],
                           "2026-12-01T00:00:00Z")
        twin = row(slug="swe-2", external_id=f"{WD}:/job/New-York/Software-Engineer_R-20482")
        report = self.fill(Api(workday=[page(row(), twin)]))
        self.assertEqual((report.new, report.elsewhere, report.known), (2, 0, 0))

    def test_on_another_system_a_number_of_the_same_kind_that_differs_is_another_job(self):
        pid = seed_posting(self.conn, self.company, "Software Engineer", location="New York, NY")
        self.conn.execute("UPDATE posting SET url = 'https://careers.mc.com/job/ny/R-20399' WHERE posting_id = ?", (pid,))
        self.assertEqual(self.fill(Api(workday=[page(row())])).new, 1)

    def test_the_same_title_in_another_city_is_added(self):
        seed_posting(self.conn, self.company, "Software Engineer", location="Austin, TX")
        self.assertEqual(self.fill(Api(workday=[page(row())])).new, 1)

    def test_a_merged_company_counts_as_the_same_company(self):
        twin = seed_company(self.conn, "Mastercard Inc")
        self.conn.execute("UPDATE company SET merged_into = ?, status = 'removed', remove_reason = 'merged' WHERE company_id = ?", (self.company, twin))
        seed_posting(self.conn, twin, "Software Engineer", location="New York, NY")
        self.assertEqual(self.fill(Api(workday=[page(row())])).elsewhere, 1)

    def test_the_same_title_and_requisition_at_a_split_record_is_not_added(self):
        twin = seed_company(self.conn, "Mastercard Technology")
        pid = seed_posting(self.conn, twin, "Software Engineer", location="Remote")
        self.conn.execute("UPDATE posting SET url = 'https://x.example/jobs/R-20481' WHERE posting_id = ?", (pid,))
        self.assertEqual(self.fill(Api(workday=[page(row())])).elsewhere, 1)
        other = row(external_id=f"{WD}:/job/New-York/Software-Engineer_R-2048", slug="b")  # not the same number
        self.assertEqual(self.fill(Api(workday=[page(other)])).new, 1)

    def test_one_job_listed_twice_in_a_pass_is_added_once(self):
        twice = row(slug="swe-2", external_id=f"{WD}:/job/New-York-NY/Software-Engineer_R-20481-1")
        self.assertEqual(self.fill(Api(workday=[page(row(), twice)])).new, 1)

    def test_a_job_the_board_closed_reopens_only_when_seen_since(self):
        self.read_by_board([ref("/job/New-York/Software-Engineer_R-20481", "Software Engineer", "New York")],
                           "2026-12-01T00:00:00Z")
        self.conn.execute("UPDATE posting SET closed_at = '2026-12-27T05:00:00Z', close_reason = 'gone_from_board'")
        self.assertEqual(self.fill(Api(workday=[page(row())])).known, 1)
        self.conn.execute("UPDATE posting SET closed_at = '2026-12-20T05:00:00Z'")
        self.assertEqual(self.fill(Api(workday=[page(row())])).reopened, 1)
        self.assertIsNone(self.postings()[0]["closed_at"])

    def test_a_job_he_closed_by_hand_stays_closed(self):
        self.fill(Api(workday=[page(row())]))
        self.conn.execute("UPDATE posting SET closed_at = '2026-12-20T05:00:00Z', close_reason = 'hand'")
        self.assertEqual(self.fill(Api(workday=[page(row())])).reopened, 0)
        self.assertIsNotNone(self.postings()[0]["closed_at"])


class HandOverTest(Case):
    """The board reads again."""
    KEEP = ref("/job/New-York/Software-Engineer_R-20481", "Software Engineer", "New York, NY",
               url=f"https://{WD}/job/New-York/Software-Engineer_R-20481")

    def setUp(self):
        super().setUp()
        self.fill(Api(workday=[page(row(), row(slug="swe-2", title="Data Engineer",
                                               external_id=f"{WD}:/job/New-York/Data-Engineer_R-20482"))]))

    def test_a_full_read_takes_over_what_it_lists_and_closes_what_is_gone(self):
        self.read_by_board([self.KEEP], AFTER_QUIET)
        first, second = self.postings()
        self.assertEqual((first["closed_at"], first["last_seen_at"]), (None, AFTER_QUIET))
        self.assertEqual((second["closed_at"], second["close_reason"]), (AFTER_QUIET, "gone_from_board"))

    def test_a_partial_read_closes_nothing(self):
        self.read_by_board([self.KEEP], AFTER_QUIET, partial=True)
        self.assertEqual([p["closed_at"] for p in self.postings()], [None, None])


class ConfirmTest(Case):
    LATER = add_seconds(NOW, 4 * 86400)

    def setUp(self):
        super().setUp()
        self.fill(Api(workday=[page(row())]))

    def ask(self, answer, now=LATER, **kw):
        api = Api(jobs={"swe-1": answer})
        report = self.fill(api, now=now, **kw)
        return report, api

    def test_a_job_shown_lately_is_not_asked_about(self):
        report, api = self.ask(None, now=add_seconds(NOW, 86400))
        self.assertEqual(report.asked, 0)

    def test_a_job_the_employer_took_down_closes(self):
        report, _ = self.ask(json_response({"data": row(closed_at="2026-12-30T00:00:00Z")}))
        self.assertEqual((report.asked, report.closed), (1, 1))
        self.assertEqual(self.postings()[0]["close_reason"], "gone_from_board")

    def test_an_open_one_moves_when_it_was_seen(self):
        report, _ = self.ask(json_response({"data": row(seen="2026-12-30T00:00:00Z")}))
        self.assertEqual((report.asked, report.closed), (1, 0))
        self.assertEqual(self.conn.execute("SELECT seen_at FROM freehire_job").fetchone()[0], "2026-12-30T00:00:00Z")

    def test_a_missing_page_says_nothing(self):
        report, _ = self.ask(status_response(404))
        self.assertEqual((report.asked, report.closed), (1, 0))
        self.assertIsNone(self.postings()[0]["closed_at"])

    def test_a_refusal_ends_the_pass(self):
        with self.assertRaises(FreehireError):
            self.ask(status_response(429))
        self.assertIsNone(self.postings()[0]["closed_at"])

    def test_a_job_its_board_has_listed_since_is_not_asked_about(self):
        self.read_by_board([HandOverTest.KEEP], add_seconds(NOW, 86400))
        report, _ = self.ask(None)
        self.assertEqual(report.asked, 0)


if __name__ == "__main__":
    unittest.main()
