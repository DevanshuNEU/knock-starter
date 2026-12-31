"""The once-a-day pass (#7B) on a real store: due boards, kept places, day stops, catch-up and the status it gives.

Recorded fixtures and made-up sites (careers.initech.example and friends); nothing here touches the network.
"""
import dataclasses
import json
import unittest
from pathlib import Path
from unittest import mock

from outreach.crawl.boardstate import load_board
from outreach.crawl.cadence import add_seconds
from outreach.crawl.config import load_crawl_config
from outreach.crawl.daily.config import DailyConfig, load_daily_config
from outreach.crawl.daily.run import due_boards, out_lines, run_daily, stop_key
from outreach.crawl.recheck import READER_CHANGED
from outreach.net import Response
from outreach.store import start_job
from tests.fakes import FakeClient
from tests.storetest import fresh_store, seed_board, seed_company
from tests.test_crawl_tick import T0 as TICK_T0, TickCase

F = Path(__file__).parent / "fixtures" / "daily"
T0 = "2026-12-01T12:00:00Z"
DAY = 86400
PH = "https://careers.initech.example"
WD = "https://globex.wd12.myworkdayjobs.com"
ROBOTS = "User-agent: *\nDisallow: /global/en/job/*/apply\nSitemap: https://careers.initech.example/sitemap.xml\n"


def day(n: int, hours: float = 0) -> str:
    return add_seconds(T0, int(n * DAY + hours * 3600))


def ok(body) -> Response:
    return Response(200, "", body.encode() if isinstance(body, str) else body, {})


def status(code: int) -> Response:
    return Response(code, "", b"", {})


def sitemap(*ids: str) -> str:
    urls = "".join(f"<url><loc>{PH}/global/en/job/{i}/{title(i).replace(' ', '-')}</loc></url>" for i in ids)
    return f'<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'


def title(job_id: str) -> str:
    return "Sales Director" if job_id.startswith("S") else f"Software Engineer {job_id}"


def job_page(job_id: str, posted: str) -> str:
    ld = {"@context": "https://schema.org", "@type": "JobPosting", "title": title(job_id), "datePosted": posted,
          "description": f"<p>Build things for job {job_id}. 2 years of experience.</p>",
          "jobLocation": {"@type": "Place", "address": {"@type": "PostalAddress", "addressLocality": "Austin",
                                                         "addressRegion": "TX", "addressCountry": "United States"}}}
    return f'<html><head><script type="application/ld+json">{json.dumps(ld)}</script></head><body></body></html>'


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class DailyCase(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_store()
        self.addCleanup(self.conn.close)
        self.cfg = dataclasses.replace(load_crawl_config(), quiet_until={})  # spacing and stops, not the calendar
        self.daily = DailyConfig()
        self.company = seed_company(self.conn, "Initech")
        self.board = seed_board(self.conn, self.company, "careers_site", "careers.initech.example")
        self.now = T0

    def run_pass(self, routes, daily=None):
        client = FakeClient(routes)
        clock = Clock()
        report = run_daily(self.conn, client, cfg=self.cfg, daily=daily or self.daily,
                           run_id=start_job(self.conn, "read_boards"), now_fn=lambda: self.now, clock=clock,
                           sleep=clock.sleep)
        self.assertEqual(client.unrouted, [])
        return report, client

    def postings(self, board_id=None):
        return {r["source_key"].rsplit(":", 1)[1]: r for r in self.conn.execute(
            "SELECT * FROM posting WHERE board_id = ? ORDER BY posting_id", (board_id or self.board,))}

    def source(self, board_id=None):
        return self.conn.execute("SELECT * FROM source_read WHERE board_id = ?", (board_id or self.board,)).fetchone()

    def site(self, ids, pages=None):
        routes = {f"{PH}/robots.txt": ok(ROBOTS), f"{PH}/sitemap.xml": ok(sitemap(*ids))}
        for job_id, posted in (pages or {}).items():
            routes[f"{PH}/global/en/job/{job_id}/{title(job_id).replace(' ', '-')}"] = ok(job_page(job_id, posted))
        return routes


class CareersSitePassTests(DailyCase):
    def test_a_good_read_writes_postings_with_their_own_dates_and_waits_a_day(self):
        report, client = self.run_pass(self.site(["E1", "S1"], {"E1": "2026-11-28"}))
        self.assertEqual((report.reads, report.ok, report.new, report.errors), (1, 1, 2, 0))
        rows = self.postings()
        self.assertEqual(rows["E1"]["posted_on"], "2026-11-28")
        self.assertEqual(rows["E1"]["location"], "Austin, TX, United States")
        self.assertIsNone(rows["S1"]["posted_on"])  # a sales job gets no page
        self.assertEqual(client.requests.count(f"{PH}/global/en/job/S1/Sales-Director"), 0)
        src = self.source()
        self.assertEqual((src["fails"], src["last_ok_at"], src["next_try_at"]), (0, T0, day(1)))
        board = load_board(self.conn, self.board)
        self.assertEqual(board.last_read, "ok")

    def test_the_same_day_sends_nothing_more(self):
        self.run_pass(self.site(["E1"], {"E1": "2026-11-28"}))
        self.now = day(0, 6)
        report, client = self.run_pass({})
        self.assertEqual((report.reads, client.requests), (0, []))

    def test_a_429_stops_the_host_for_the_day_and_the_board_keeps_its_place(self):
        other = seed_board(self.conn, seed_company(self.conn, "Initrode"), "careers_site", "careers.initech.example.co")
        self.conn.execute("UPDATE board SET active = 0 WHERE board_id = ?", (other,))
        report, client = self.run_pass({f"{PH}/robots.txt": status(429)})
        self.assertEqual((report.reads, report.errors, report.refused), (1, 1, 1))
        self.assertEqual(report.stopped, ("careers_site:careers.initech.example",))
        self.assertEqual(client.requests, [f"{PH}/robots.txt"])
        board = load_board(self.conn, self.board)
        self.assertEqual((board.last_read, board.error_streak), ("error", 1))  # shows on the Broken card
        stop = self.conn.execute("SELECT * FROM source_stop").fetchone()
        self.assertEqual((stop["stop_key"], stop["began_at"], stop["ends_at"]), ("careers.initech.example", T0, day(1)))
        self.assertEqual((self.source()["fails"], self.source()["out_at"]), (1, T0))
        self.now = day(0, 12)
        report, client = self.run_pass({})
        self.assertEqual(client.requests, [])

    def test_a_board_on_a_host_stopped_by_an_earlier_run_waits_without_a_request(self):
        self.conn.execute("INSERT INTO source_stop(reader, stop_key, began_at, ends_at, why) "
                          "VALUES ('careers_site', 'careers.initech.example', ?, ?, 'HTTP 429')", (T0, day(1)))
        report, client = self.run_pass({})
        self.assertEqual((report.reads, report.waiting, client.requests), (0, 1, []))

    def test_a_reader_change_brings_a_failed_board_back_at_once(self):
        # 2026-12-26: three careers sites waited out 3 days between tries after the reader learned to read them.
        self.run_pass({f"{PH}/robots.txt": status(404), f"{PH}/sitemap.xml": ok("<html></html>")})
        self.assertEqual(self.source()["fails"], 1)
        self.now = day(0, 6)
        self.assertEqual(due_boards(self.conn, self.now, self.daily), [])
        with mock.patch.dict(READER_CHANGED, {"careers_site": day(0, 1)}):
            self.assertEqual([b.board_id for _, b in due_boards(self.conn, self.now, self.daily)], [self.board])
        with mock.patch.dict(READER_CHANGED, {"careers_site": T0}):  # tried since the change: it waits as before
            self.assertEqual(due_boards(self.conn, self.now, self.daily), [])

    def test_the_off_switch_sends_nothing(self):
        daily = load_daily_config(F / "off.toml")
        self.assertFalse(daily.reads("careers_site"))
        report, client = self.run_pass({}, daily=daily)
        self.assertEqual((report.reads, client.requests), (0, []))
        self.assertEqual(load_board(self.conn, self.board).last_read, None)

    def test_robots_txt_is_asked_once_a_day_across_runs(self):
        self.run_pass(self.site(["E1"], {"E1": "2026-11-28"}))
        self.conn.execute("UPDATE source_read SET next_try_at = NULL")  # read again the same day
        self.now = day(0, 3)
        _, client = self.run_pass({f"{PH}/sitemap.xml": ok(sitemap("E1"))})
        self.assertNotIn(f"{PH}/robots.txt", client.requests)


class CatchUpTests(DailyCase):
    """The owner's rule (Dec 21): nothing is missed. Late is fine, but every posting comes through."""

    def test_three_refused_days_then_a_good_read_bring_every_posting_from_those_days(self):
        # Day 0: a good read finds two postings.
        self.run_pass(self.site(["E1", "S1"], {"E1": "2026-11-30"}))
        self.assertEqual(set(self.postings()), {"E1", "S1"})

        # Days 1, 2 and 3: the site answers 429. One request a day, the board keeps its place, the outage is counted.
        for n in (1, 2, 3):
            self.now = day(n)
            report, client = self.run_pass({f"{PH}/robots.txt": status(429)})
            self.assertEqual(client.requests, [f"{PH}/robots.txt"], f"day {n}")
            self.assertEqual((report.refused, self.source()["fails"], self.source()["out_at"]), (1, n, day(1)))
        self.assertEqual(self.source()["next_try_at"], day(5))  # 1, 1, then 2 days
        board = load_board(self.conn, self.board)
        self.assertEqual((board.last_read, board.error_streak), ("error", 3))
        self.assertIn("Careers site careers.initech.example out 2 days (HTTP 429), 1 board waiting", report.out[0])

        # Day 4: waiting out the back-off, nothing is sent.
        self.now = day(4)
        report, client = self.run_pass({})
        self.assertEqual((report.reads, client.requests), (0, []))
        self.assertTrue(any("out 3 days" in line for line in out_lines(self.conn, self.now)))

        # Day 5: the site answers. Every posting listed while it was out arrives, each with its own date.
        self.now = day(5)
        missed = {"E2": "2026-12-02", "E3": "2026-12-03", "E4": "2026-12-04"}
        report, client = self.run_pass(self.site(["E1", "S1", "E2", "S2", "E3", "E4"], missed))
        self.assertEqual((report.ok, report.new, report.errors), (1, 4, 0))
        rows = self.postings()
        self.assertEqual(set(rows), {"E1", "S1", "E2", "S2", "E3", "E4"})
        for job_id, posted in missed.items():
            self.assertEqual(rows[job_id]["posted_on"], posted, job_id)
            self.assertEqual(rows[job_id]["first_seen_at"], day(5))
            self.assertLess(rows[job_id]["list_at"], day(5), job_id)  # listed by its own date, not the late find
            self.assertEqual(rows[job_id]["list_at"][:10], posted)
            self.assertEqual(rows[job_id]["seen_gap_s"], 5 * DAY)  # found 5 days after the last good read
        self.assertEqual(rows["S2"]["list_at"], day(5))  # no page, no date: honest about when it was seen
        self.assertEqual(rows["S2"]["seen_gap_s"], 5 * DAY)
        self.assertIsNone(rows["E1"]["closed_at"])
        src = self.source()
        self.assertEqual((src["fails"], src["out_at"], src["last_ok_at"]), (0, None, day(5)))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM source_stop").fetchone()[0], 0)
        self.assertEqual(load_board(self.conn, self.board).last_read, "ok")
        self.assertEqual(out_lines(self.conn, self.now), [])

    def test_a_site_out_past_the_page_cap_catches_up_over_the_next_days(self):
        self.run_pass(self.site(["E1"], {"E1": "2026-11-30"}))
        self.now = day(1)
        self.run_pass({f"{PH}/robots.txt": status(429)})
        ids = ["E1", "E2", "E3", "E4"]
        pages = {"E1": "2026-11-30", "E2": "2026-12-01", "E3": "2026-12-02", "E4": "2026-12-02"}
        capped = DailyConfig(pages_per_read=1)
        fetched = []
        for n in (2, 3, 4):
            self.now = day(n)
            _, client = self.run_pass(self.site(ids, pages), daily=capped)
            fetched += [u for u in client.requests if "/job/" in u]
            if n == 2:  # every posting arrives on the first good day, the ones not paged yet from the address only
                self.assertEqual(set(self.postings()), set(ids))
        self.assertEqual(len(fetched), 3)  # one page a day, the cap, each a different posting
        self.assertEqual(len(set(fetched)), 3)
        rows = self.postings()
        self.assertEqual({i: rows[i]["title"] for i in ids}, {i: title(i) for i in ids})
        texts = self.conn.execute("SELECT count(*) FROM posting p JOIN posting_body b USING (posting_id) "
                                  "WHERE p.board_id = ?", (self.board,)).fetchone()[0]
        self.assertEqual(texts, 4)
        self.assertEqual(rows["E2"]["posted_on"], "2026-12-01")


class WorkdaySitemapPassTests(DailyCase):
    TOKEN = "globex.wd12/globex_careers"
    CXS_ID = "/job/McLean-VA/Software-Engineer-II--Go--AWS-_R100001"

    def setUp(self):
        super().setUp()
        self.conn.execute("UPDATE board SET active = 0 WHERE board_id = ?", (self.board,))
        self.wd = seed_board(self.conn, seed_company(self.conn, "Globex"), "workday", self.TOKEN)

    def refused_by_list_api(self, when=T0, good=None):
        self.conn.execute("UPDATE board SET last_read = 'error', last_read_at = ?, error_streak = 1, streak_since = ?, "
                          "last_error = 'HTTP 429', last_good_read_at = ? WHERE board_id = ?",
                          (when, when, good, self.wd))

    def routes(self):
        return {f"{WD}/robots.txt": ok((F / "workday_robots.txt").read_bytes()),
                f"{WD}/Globex_Careers/siteMap.xml": ok((F / "workday_sitemap.xml").read_bytes()),
                f"{WD}/Globex_Careers{self.CXS_ID}": ok((F / "workday_job.html").read_bytes()),
                f"{WD}/Globex_Careers/job/Richmond-VA/Backend-Engineer_R100004": status(404)}

    def test_only_a_board_the_list_api_refused_is_read_by_sitemap(self):
        self.assertEqual(due_boards(self.conn, T0, self.daily), [])
        self.refused_by_list_api(good=day(-0.5))  # a good read 12 hours ago: the list API is still trusted
        self.assertEqual(due_boards(self.conn, T0, self.daily), [])
        self.refused_by_list_api(good=day(-1))
        self.assertEqual([r for r, _ in due_boards(self.conn, T0, self.daily)], ["workday_sitemap"])

    def test_the_sitemap_fills_in_while_the_list_api_is_refused_and_never_overwrites_its_titles(self):
        self.conn.execute(
            "INSERT INTO posting(company_id, board_id, source_key, title, location, first_seen_at, last_seen_at) "
            "SELECT company_id, board_id, ?, 'Software Engineer II (Go, AWS) [from the list API]', 'McLean, VA', ?, ? "
            "FROM board WHERE board_id = ?", (f"workday:{self.TOKEN}:{self.CXS_ID}", day(-3), day(-3), self.wd))
        self.refused_by_list_api(good=day(-3))
        report, client = self.run_pass(self.routes())
        self.assertEqual((report.ok, report.new), (1, 2))
        rows = self.postings(self.wd)
        self.assertEqual(rows[self.CXS_ID]["title"], "Software Engineer II (Go, AWS) [from the list API]")
        self.assertEqual(set(rows), {"/job/New-York-NY/Senior-Business-Analyst---Risk_R100002", self.CXS_ID,
                                     "/job/Toronto-ON/Software-Engineer--Data-_R100003"})  # Richmond's page: gone
        self.assertEqual(client.requests.count(f"{WD}/robots.txt"), 1)
        self.assertEqual(load_board(self.conn, self.wd).last_read, "ok")

    def test_a_refused_sitemap_leaves_the_board_to_the_list_api(self):
        self.refused_by_list_api(good=day(-3))
        report, client = self.run_pass({f"{WD}/robots.txt": Response(429, "", (F / "workday_429.html").read_bytes(), {})})
        self.assertEqual((report.refused, report.stopped), (1, ("workday_sitemap:wd12.myworkdayjobs.com",)))
        board = load_board(self.conn, self.wd)
        self.assertEqual((board.last_read_at, board.error_streak), (T0, 1))  # not written by this reader
        self.assertEqual(self.source(self.wd)["stop_key"], "wd12.myworkdayjobs.com")

    def test_stop_keys(self):
        self.assertEqual(stop_key("workday_sitemap", "Globex.WD12.myworkdayjobs.com"), "wd12.myworkdayjobs.com")
        self.assertEqual(stop_key("careers_site", "careers.initech.example"), "careers.initech.example")


class JobvitePassTests(DailyCase):
    def test_a_jobvite_board_reads_its_list_page(self):
        self.conn.execute("UPDATE board SET active = 0 WHERE board_id = ?", (self.board,))
        jv = seed_board(self.conn, seed_company(self.conn, "Acme"), "jobvite", "acme")
        routes = {"https://jobs.jobvite.com/robots.txt": status(404),
                  "https://jobs.jobvite.com/acme/jobs": ok((F / "jobvite_list.html").read_bytes()),
                  "https://jobs.jobvite.com/acme/job/ogcSAfwE": ok((F / "jobvite_job.html").read_bytes()),
                  "https://jobs.jobvite.com/acme/job/oA7SAfwT": ok((F / "jobvite_job.html").read_bytes())}
        report, _ = self.run_pass(routes)
        self.assertEqual((report.ok, report.new), (1, 4))
        self.assertEqual(self.source(jv)["reader"], "jobvite")
        body = self.conn.execute("SELECT b.body FROM posting p JOIN posting_body b USING (posting_id) "
                                 "WHERE p.source_key = 'jobvite:acme:ogcSAfwE'").fetchone()
        self.assertIn("distributed systems", body[0])


class TickStatusTests(TickCase):
    """The pass runs inside the tick, writes into its read_boards run and shows in its status like the other readers."""

    def site(self):
        return {f"{PH}/robots.txt": ok(ROBOTS), f"{PH}/sitemap.xml": ok(sitemap("E1", "S1")),
                f"{PH}/global/en/job/E1/Software-Engineer-E1": ok(job_page("E1", "2026-10-20"))}

    def test_the_tick_runs_the_pass_and_counts_it(self):
        bid = self.board("careers.initech.example", ats="careers_site")
        self.tick(self.site())
        job, = self.jobs("read_boards")
        summary = json.loads(job["summary"])
        self.assertEqual((summary["daily_read"], summary["daily_new"], summary["sources_out"]), (1, 2, 0))
        self.assertEqual(summary["daily"]["by_reader"]["careers_site"]["ok"], 1)
        read, = self.reads(bid)
        self.assertEqual((read["run_id"], read["result"]), (job["run_id"], "ok"))

    def test_a_workday_list_api_refusal_never_stops_its_sitemap(self):
        bid = self.board("globex.wd12/globex_careers", ats="workday")
        self.read_before(bid, 3 * DAY, result="error", error_streak=2)
        self.conn.execute("UPDATE board SET last_good_read_at = ? WHERE board_id = ?",
                          (add_seconds(TICK_T0, -4 * DAY), bid))
        routes = {("POST", f"{WD}/wday/cxs/globex/globex_careers/jobs"): status(429),
                  f"{WD}/robots.txt": ok((F / "workday_robots.txt").read_bytes()),
                  f"{WD}/Globex_Careers/siteMap.xml": ok((F / "workday_sitemap.xml").read_bytes()),
                  f"{WD}/Globex_Careers/job/McLean-VA/Software-Engineer-II--Go--AWS-_R100001":
                      ok((F / "workday_job.html").read_bytes()),
                  f"{WD}/Globex_Careers/job/Richmond-VA/Backend-Engineer_R100004": status(404)}
        self.tick(routes)
        summary = json.loads(self.jobs("read_boards")[0]["summary"])
        self.assertIn("wd12.myworkdayjobs.com", summary["tripped"])
        self.assertEqual((summary["daily_read"], summary["daily_new"]), (1, 3))
        self.assertEqual(self.row(bid)["last_read"], "ok")

    def test_a_source_out_more_than_a_day_shows_with_how_long(self):
        bid = self.board("careers.initech.example", ats="careers_site")
        began = add_seconds(TICK_T0, -2 * DAY - 3600)
        self.conn.execute("INSERT INTO source_stop(reader, stop_key, began_at, ends_at, why) "
                          "VALUES ('careers_site', 'careers.initech.example', ?, ?, 'HTTP 429')",
                          (began, add_seconds(TICK_T0, 3600)))
        self.conn.execute("INSERT INTO source_read(board_id, reader, stop_key, last_try_at, out_at, fails, "
                          "next_try_at, last_error) VALUES (?, 'careers_site', 'careers.initech.example', ?, ?, 2, ?, "
                          "'stopped for the day: HTTP 429')", (bid, began, began, add_seconds(TICK_T0, 3600)))
        self.tick({})
        job, = self.jobs("read_boards")
        self.assertIn("Sources out more than a day: Careers site careers.initech.example out 2 days (HTTP 429), "
                      "1 board waiting; next try after", job["error"])
        self.assertEqual(json.loads(job["summary"])["sources_out"], 1)


class LabelTests(unittest.TestCase):
    def test_the_company_page_names_the_new_kinds_in_plain_words_with_a_link(self):
        from outreach.api.queries.company import ATS_LABELS, ATS_URLS
        self.assertEqual((ATS_LABELS["careers_site"], ATS_LABELS["jobvite"]), ("Careers site", "Jobvite"))
        self.assertEqual(ATS_URLS["careers_site"].format(t="careers.initech.example"), "https://careers.initech.example")
        self.assertEqual(ATS_URLS["jobvite"].format(t="acme"), "https://jobs.jobvite.com/acme/jobs")


if __name__ == "__main__":
    unittest.main()
