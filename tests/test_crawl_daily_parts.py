"""The once-a-day readers' parts (#7B): robots.txt, sitemaps, job pages, job addresses and the client's politeness.

Recorded fixtures with made-up company names (tests/fixtures/daily); nothing here touches the network.
"""
import gzip
import unittest
from pathlib import Path

from outreach.crawl.base import Validators
from outreach.crawl.daily.client import DailyClient, Disallowed, Refused, refusal
from outreach.crawl.daily.jobpage import page_text, parse_job_page
from outreach.crawl.daily.readers import (CareersSiteReader, JobviteReader, Limits, WorkdaySitemapReader,
                                          careers_job, jobvite_rows, workday_job)
from outreach.crawl.daily.robots import ALLOW_ALL, from_answer, parse_robots
from outreach.crawl.daily.run import stop_key
from outreach.crawl.daily.sitemap import parse_sitemap
from outreach.net import FetchError, Response, USER_AGENT
from tests.fakes import FakeClient

F = Path(__file__).parent / "fixtures" / "daily"
WD = "https://globex.wd12.myworkdayjobs.com"
PH = "https://careers.initech.example"


def fixture(name: str, status: int = 200, headers=None) -> Response:
    return Response(status, "", (F / name).read_bytes(), headers or {})


def status(code: int) -> Response:
    return Response(code, "", b"", {})


class Clock:
    def __init__(self):
        self.t = 0.0
        self.slept: list[float] = []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def client(routes, reader="careers_site", *, gap=3.0, group_gap=None, clock=None, stopped=None):
    fake = FakeClient(routes)
    clock = clock or Clock()
    daily = DailyClient(fake, reader, user_agent=USER_AGENT, page_gap_s=gap,
                        group_gap_s=gap if group_gap is None else group_gap,
                        stop_key_of=lambda h: stop_key(reader, h), stopped=stopped, clock=clock, sleep=clock.sleep)
    return daily, fake, clock


class RobotsTests(unittest.TestCase):
    def test_longest_match_wins_and_allow_wins_a_tie(self):
        r = parse_robots("User-agent: *\nDisallow: /jobs/\nAllow: /jobs/open\nDisallow: /x\nAllow: /x\n")
        self.assertFalse(r.allows("/jobs/123"))
        self.assertTrue(r.allows("/jobs/open/1"))
        self.assertTrue(r.allows("/x"))
        self.assertTrue(r.allows("/other"))

    def test_wildcards_and_end_anchor(self):
        r = parse_robots("User-agent: *\nDisallow: */apply\nDisallow: /*.pdf$\n")
        self.assertFalse(r.allows("/us/en/job/1/apply"))
        self.assertFalse(r.allows("https://x.example/a/b.pdf"))
        self.assertTrue(r.allows("/a/b.pdf?x=1"))
        self.assertTrue(r.allows("/us/en/job/1/title"))

    def test_the_crawlers_own_group_beats_the_star_group(self):
        r = parse_robots("User-agent: *\nDisallow: /\n\nUser-agent: outreach-crawler\nDisallow: /private\n")
        self.assertTrue(r.allows("/jobs"))
        self.assertFalse(r.allows("/private/1"))
        only_bot = parse_robots("User-agent: LinkedInBot\nAllow: /\n\nUser-agent: *\nDisallow: /\n")
        self.assertFalse(only_bot.allows("/jobs"))

    def test_sitemaps_are_kept_wherever_they_stand(self):
        r = parse_robots((F / "phenom_robots.txt").read_text())
        self.assertEqual(r.sitemaps, ("https://careers.initech.example/ca/fr/sitemap_index.xml",
                                      "https://careers.initech.example/global/en/sitemap_index.xml"))
        self.assertFalse(r.allows("/global/en/job/1/apply"))

    def test_a_missing_robots_txt_allows_everything(self):
        self.assertEqual(from_answer(404, "<html>Not Found</html>"), ALLOW_ALL)
        with self.assertRaises(ValueError):
            from_answer(503, "")


class SitemapTests(unittest.TestCase):
    def test_urlset_with_lastmod(self):
        s = parse_sitemap(fixture("phenom_sitemap1.xml").body)
        self.assertFalse(s.index)
        self.assertEqual(len(s.entries), 4)
        self.assertEqual(s.entries[2].lastmod, "2026-12-10T16:58:21+00:00")

    def test_index_and_gzip(self):
        s = parse_sitemap(gzip.compress(fixture("phenom_index_en.xml").body))
        self.assertTrue(s.index)
        self.assertEqual([e.loc for e in s.entries], [f"{PH}/global/en/sitemap1.xml", f"{PH}/global/en/sitemap2.xml"])

    def test_an_html_page_is_not_an_empty_sitemap(self):
        with self.assertRaises(ValueError):
            parse_sitemap(fixture("workday_429.html").body)

    def test_entities_are_unescaped_and_never_expanded(self):
        body = (b'<!DOCTYPE x [<!ENTITY a "aaaaaaaaaa">]><urlset><url><loc>https://a.example/jobs/1/x?a=1&amp;b=2'
                b'</loc></url><url><loc>&a;</loc></url></urlset>')
        self.assertEqual([e.loc for e in parse_sitemap(body).entries], ["https://a.example/jobs/1/x?a=1&b=2"])


    def test_a_job_feed_in_place_of_a_sitemap_gives_its_job_links(self):
        # Skyworks (SuccessFactors), 2026-12-26: /sitemap.xml is a Google jobs feed, an RSS list with one item a job.
        body = (b'<?xml version="1.0"?><rss version="2.0" xmlns:g="http://base.google.com/ns/1.0"><channel>'
                b'<title>Careers</title><link>https://careers.acme.example</link>'
                b'<item><title>Firmware Engineer (Austin, US)</title><description><![CDATA[&lt;link&gt;x&lt;/link&gt;]]>'
                b'</description><link>https://careers.acme.example/job/Austin-Firmware-Engineer-TX-78701/1456919600/</link>'
                b'<g:id>1456919600</g:id></item></channel></rss>')
        s = parse_sitemap(body)
        self.assertEqual((s.index, [e.loc for e in s.entries]),
                         (False, ["https://careers.acme.example/job/Austin-Firmware-Engineer-TX-78701/1456919600/"]))


class JobPageTests(unittest.TestCase):
    def test_workday_json_ld(self):
        p = parse_job_page(fixture("workday_job.html").text())
        self.assertEqual((p.title, p.location, p.country, p.posted_on),
                         ("Software Engineer II (Go, AWS)", "McLean, VA, United States of America",
                          "United States of America", "2026-12-19"))
        self.assertIn("2 years of experience", p.text)
        self.assertTrue(page_text(p).startswith("Locations: McLean, VA"))

    def test_phenom_escaped_description(self):
        p = parse_job_page(fixture("phenom_job.html").text())
        self.assertEqual(p.title, "Software Engineer, App Development")
        self.assertEqual(p.location, "San Jose, California, United States of America")
        self.assertNotIn("<p>", p.text)
        self.assertIn("Build the apps", p.text)

    def test_successfactors_microdata(self):
        p = parse_job_page(fixture("successfactors_job.html").text())
        self.assertEqual((p.title, p.location, p.posted_on),
                         ("Software Engineer (Hooli, North Reading, MA)", "North Reading, MA, US", "2026-12-15"))
        self.assertIn("2+ years of C++", p.text)

    def test_jobvite_page(self):
        p = parse_job_page(fixture("jobvite_job.html").text())
        self.assertEqual((p.title, p.location, p.posted_on), ("Software Engineer", "San Jose, California", None))
        self.assertIn("distributed systems", p.text)

    def test_a_page_with_no_job_is_none(self):
        self.assertIsNone(parse_job_page(fixture("challenge.html").text()))


class AddressTests(unittest.TestCase):
    def test_workday_address_keeps_the_list_api_id(self):
        job = workday_job(f"{WD}/Globex_Careers/job/McLean-VA/Software-Engineer-II--Go--AWS-_R100001",
                          "globex_careers")
        self.assertEqual(job.native_id, "/job/McLean-VA/Software-Engineer-II--Go--AWS-_R100001")
        self.assertEqual((job.title, job.location, job.rough), ("Software Engineer II Go AWS", "McLean, VA", True))
        self.assertEqual(workday_job(f"{WD}/en-US/Globex_Careers/job/X/Y_R1", "Globex_Careers").native_id,
                         "/job/X/Y_R1")
        self.assertIsNone(workday_job(f"{WD}/Other_Site/job/X/Y_R1", "Globex_Careers"))
        self.assertIsNone(workday_job(f"{WD}/Globex_Careers/details/X", "Globex_Careers"))

    def test_careers_site_addresses(self):
        cases = {
            "https://jobs.umbrella.example/job/mountain-view/staff-software-engineer/27595/104868493264":
                ("104868493264", "staff software engineer", "mountain view"),
            "https://jobs.hooli.example/Hooli/job/North-Reading-Software-Engineer-%28Hooli%29/1458999400/":
                ("1458999400", "North Reading Software Engineer (Hooli)", ""),
            f"{PH}/global/en/job/INITGLOBAL2032156EXTERNALENGLOBAL/Software-Engineer-App-Development":
                ("INITGLOBAL2032156EXTERNALENGLOBAL", "Software Engineer App Development", ""),
            "https://careers.vandelay.example/jobs/jbr0002160/staff-product-manager/":
                ("jbr0002160", "staff product manager", ""),
            "https://careers.vandelay.example/us/en/jobs/R-1075582": ("R-1075582", "", ""),
        }
        for url, want in cases.items():
            with self.subTest(url=url):
                self.assertEqual(careers_job(url), want)
        for url in (f"{PH}/global/en", f"{PH}/global/en/c/engineering-jobs",
                    "https://jobs.umbrella.example/category/software-engineering-jobs/27595/68357/1"):
            self.assertIsNone(careers_job(url), url)

    def test_jobvite_rows(self):
        rows = jobvite_rows(fixture("jobvite_list.html").text(), "acme")
        self.assertEqual(rows, [("ogcSAfwE", "Software Engineer", "San Jose, California"),
                                ("oSHaBfw4", "Senior Financial Analyst", "Mexico City, Mexico"),
                                ("oTX8Afwi", "Sales Specialist", "4 Locations"),
                                ("oA7SAfwT", "Member of Technical Staff", "4 Locations")])


class ClientPolitenessTests(unittest.TestCase):
    """Every rule of the brief that the client keeps: robots.txt, the declared User-Agent, the gap, the day stop."""

    def robots_ok(self, host="careers.initech.example", text="User-agent: *\nDisallow: /private\n"):
        return {f"https://{host}/robots.txt": Response(200, "", text.encode(), {})}

    def test_robots_txt_first_and_a_disallowed_path_is_never_sent(self):
        c, fake, _ = client(self.robots_ok())
        with self.assertRaises(Disallowed):
            c.get(f"{PH}/private/jobs")
        self.assertEqual(fake.requests, [f"{PH}/robots.txt"])

    def test_robots_txt_is_asked_once_per_host(self):
        routes = self.robots_ok() | {f"{PH}/a": status(200), f"{PH}/b": status(200)}
        c, fake, _ = client(routes)
        c.get(f"{PH}/a")
        c.get(f"{PH}/b")
        self.assertEqual(fake.requests.count(f"{PH}/robots.txt"), 1)

    def test_only_the_declared_user_agent_on_every_request(self):
        routes = self.robots_ok() | {f"{PH}/a": status(200), f"{PH}/b": status(200)}
        c, fake, _ = client(routes)
        c.get(f"{PH}/a")
        c.get(f"{PH}/b")
        self.assertEqual({tuple(sorted(h.items())) for _, _, h, _ in fake.calls}, {(("User-Agent", USER_AGENT),)})
        with self.assertRaises(ValueError):
            DailyClient(fake, "careers_site", user_agent="bot (me@example.com)", page_gap_s=1, group_gap_s=1,
                        stop_key_of=str)

    def test_a_gap_between_requests_to_one_host(self):
        routes = self.robots_ok() | {f"{PH}/a": status(200), f"{PH}/b": status(200)}
        c, fake, clock = client(routes, gap=3.0)
        starts = []
        real = fake._answer

        def timed(*args):
            starts.append(clock.t)
            return real(*args)
        fake._answer = timed
        c.get(f"{PH}/a")
        c.get(f"{PH}/b")
        self.assertEqual(starts, [0.0, 3.0, 6.0])

    def test_a_workday_data_center_is_spaced_across_its_tenants(self):
        routes = {}
        for t in ("aa", "bb"):
            routes[f"https://{t}.wd12.myworkdayjobs.com/robots.txt"] = status(404)
        c, fake, clock = client(routes, reader="workday_sitemap", gap=3.0, group_gap=10.0)
        c.robots("aa.wd12.myworkdayjobs.com")
        c.robots("bb.wd12.myworkdayjobs.com")
        self.assertEqual(clock.t, 10.0)

    def test_429_403_a_challenge_and_a_timeout_each_stop_the_host_for_the_day(self):
        answers = {"429": status(429), "403": status(403), "challenge": fixture("challenge.html"),
                   "timeout": FetchError("timeout", "slow"), "server": status(503)}
        for name, answer in answers.items():
            with self.subTest(answer=name):
                routes = self.robots_ok() | {f"{PH}/a": answer}
                c, fake, _ = client(routes)
                with self.assertRaises(Refused) as cm:
                    c.get(f"{PH}/a")
                self.assertEqual(cm.exception.stop_key, "careers.initech.example")
                with self.assertRaises(Refused):  # nothing more is sent to it
                    c.get(f"{PH}/b")
                self.assertEqual(fake.requests, [f"{PH}/robots.txt", f"{PH}/a"])
                self.assertEqual(list(c.new_stops), ["careers.initech.example"])

    def test_a_refused_robots_txt_stops_before_any_other_request(self):
        routes = {"https://hp.wd5.myworkdayjobs.com/robots.txt": fixture("workday_429.html", 429)}
        c, fake, _ = client(routes, reader="workday_sitemap")
        with self.assertRaises(Refused):
            c.get("https://hp.wd5.myworkdayjobs.com/External/siteMap.xml")
        with self.assertRaises(Refused):  # the whole data center waits, other tenants included
            c.get("https://visa.wd5.myworkdayjobs.com/Visa/siteMap.xml")
        self.assertEqual(fake.requests, ["https://hp.wd5.myworkdayjobs.com/robots.txt"])
        self.assertEqual(c.new_stops, {"wd5.myworkdayjobs.com": "HTTP 429"})

    def test_a_host_stopped_earlier_today_gets_nothing(self):
        c, fake, _ = client({}, stopped={"careers.initech.example": "HTTP 429"})
        with self.assertRaises(Refused):
            c.get(f"{PH}/a")
        self.assertEqual(fake.requests, [])

    def test_a_page_that_mentions_recaptcha_is_no_challenge(self):
        self.assertIsNone(refusal(fixture("phenom_job.html")))
        self.assertEqual(refusal(fixture("workday_429.html", 429)), "HTTP 429")


class ReaderTests(unittest.TestCase):
    def workday_routes(self):
        return {f"{WD}/robots.txt": fixture("workday_robots.txt"),
                f"{WD}/Globex_Careers/siteMap.xml": fixture("workday_sitemap.xml"),
                f"{WD}/Globex_Careers/job/McLean-VA/Software-Engineer-II--Go--AWS-_R100001": fixture("workday_job.html"),
                f"{WD}/Globex_Careers/job/Richmond-VA/Backend-Engineer_R100004": status(404)}

    def test_workday_sitemap_pages_only_new_jobs_that_pass_the_filters(self):
        c, fake, _ = client(self.workday_routes(), reader="workday_sitemap")
        res = WorkdaySitemapReader(c).list("globex.wd12/globex_careers", Validators())
        self.assertEqual(res.result, "ok")
        self.assertFalse(res.partial)
        by_id = {j.native_id: j for j in res.jobs}
        # The analyst (not engineering) and Toronto (outside the US) get no page; Richmond's page says it is gone.
        self.assertEqual(sorted(by_id), ["/job/McLean-VA/Software-Engineer-II--Go--AWS-_R100001",
                                         "/job/New-York-NY/Senior-Business-Analyst---Risk_R100002",
                                         "/job/Toronto-ON/Software-Engineer--Data-_R100003"])
        full = by_id["/job/McLean-VA/Software-Engineer-II--Go--AWS-_R100001"]
        self.assertEqual((full.title, full.posted_on, full.rough), ("Software Engineer II (Go, AWS)", "2026-12-19",
                                                                     False))
        self.assertTrue(by_id["/job/Toronto-ON/Software-Engineer--Data-_R100003"].rough)
        self.assertEqual(sum(1 for u in fake.requests if "/job/" in u), 2)
        self.assertEqual(fake.unrouted, [])

    def test_known_jobs_get_no_page(self):
        known = {"/job/McLean-VA/Software-Engineer-II--Go--AWS-_R100001", "/job/Richmond-VA/Backend-Engineer_R100004"}
        c, fake, _ = client(self.workday_routes(), reader="workday_sitemap")
        res = WorkdaySitemapReader(c, known=known).list("globex.wd12/globex_careers", Validators())
        self.assertEqual(len(res.jobs), 4)
        self.assertTrue(all(j.rough for j in res.jobs))
        self.assertFalse(any("/job/" in u for u in fake.requests))

    def test_the_page_cap_and_the_time_budget_hold(self):
        c, fake, _ = client(self.workday_routes(), reader="workday_sitemap")
        WorkdaySitemapReader(c, limits=Limits(pages_per_read=0)).list("globex.wd12/globex_careers", Validators())
        self.assertFalse(any("/job/" in u for u in fake.requests))
        c, fake, _ = client(self.workday_routes(), reader="workday_sitemap")
        WorkdaySitemapReader(c, should_stop=lambda: True).list("globex.wd12/globex_careers", Validators())
        self.assertFalse(any("/job/" in u for u in fake.requests))

    def test_a_refusal_while_paging_keeps_the_list(self):
        routes = self.workday_routes()
        routes[f"{WD}/Globex_Careers/job/McLean-VA/Software-Engineer-II--Go--AWS-_R100001"] = status(429)
        c, fake, _ = client(routes, reader="workday_sitemap")
        reader = WorkdaySitemapReader(c)
        res = reader.list("globex.wd12/globex_careers", Validators())
        self.assertEqual((res.result, len(res.jobs)), ("ok", 4))
        self.assertIsNotNone(reader.refused)
        self.assertEqual(sum(1 for u in fake.requests if "/job/" in u), 1)  # Richmond is not asked after the 429

    def test_a_refused_sitemap_is_an_error(self):
        routes = self.workday_routes()
        routes[f"{WD}/Globex_Careers/siteMap.xml"] = fixture("workday_429.html", 429)
        c, _, _ = client(routes, reader="workday_sitemap")
        res = WorkdaySitemapReader(c).list("globex.wd12/globex_careers", Validators())
        self.assertEqual((res.result, res.http_status), ("error", 429))
        self.assertIn("stopped for the day", res.error)

    def phenom_routes(self):
        return {f"{PH}/robots.txt": fixture("phenom_robots.txt"),
                f"{PH}/ca/fr/sitemap_index.xml": fixture("phenom_index_fr.xml"),
                f"{PH}/global/en/sitemap_index.xml": fixture("phenom_index_en.xml"),
                f"{PH}/ca/fr/sitemap1.xml": fixture("phenom_sitemap_fr.xml"),
                f"{PH}/global/en/sitemap1.xml": fixture("phenom_sitemap1.xml"),
                f"{PH}/global/en/sitemap2.xml": fixture("phenom_sitemap2.xml"),
                f"{PH}/global/en/job/INITGLOBAL2032156EXTERNALENGLOBAL/Software-Engineer-App-Development":
                    fixture("phenom_job.html"),
                f"{PH}/global/en/job/INITGLOBAL2032333EXTERNALENGLOBAL/Senior-System-Level-Test-Engineer-ASIC-Engineer":
                    fixture("phenom_job.html")}

    def test_phenom_site_through_its_sitemap_index(self):
        c, fake, _ = client(self.phenom_routes())
        res = CareersSiteReader(c, limits=Limits(pages_per_read=1)).list("careers.initech.example", Validators())
        self.assertEqual(res.result, "ok")
        by_id = {j.native_id: j for j in res.jobs}
        self.assertEqual(sorted(by_id), ["INITGLOBAL2032156EXTERNALENGLOBAL", "INITGLOBAL2032249EXTERNALENGLOBAL",
                                         "INITGLOBAL2032333EXTERNALENGLOBAL"])
        first = by_id["INITGLOBAL2032156EXTERNALENGLOBAL"]  # listed in French and English: the English one is kept
        self.assertIn("/global/en/", first.url)
        self.assertEqual((first.title, first.posted_on), ("Software Engineer, App Development", "2026-12-18"))
        self.assertEqual(sum(1 for u in fake.requests if "/job/" in u), 1)  # the cap of one page
        self.assertEqual(fake.unrouted, [])

    def test_talentbrew_and_successfactors(self):
        routes = {"https://jobs.umbrella.example/robots.txt": Response(200, "", b"User-agent: *\nDisallow:/search-jobs/\n", {}),
                  "https://jobs.umbrella.example/sitemap.xml": fixture("talentbrew_sitemap.xml")}
        c, _, _ = client(routes)
        res = CareersSiteReader(c, limits=Limits(pages_per_read=0)).list("jobs.umbrella.example", Validators())
        self.assertEqual({(j.native_id, j.title, j.location) for j in res.jobs},
                         {("104868493264", "staff software engineer", "mountain view"),
                          ("104887430592", "regional marketing manager", "sacramento")})
        routes = {"https://jobs.hooli.example/robots.txt": status(404),
                  "https://jobs.hooli.example/sitemap.xml": fixture("successfactors_sitemap.xml"),
                  "https://jobs.hooli.example/Hooli/job/North-Reading-Software-Engineer-%28Hooli%2C-North-Reading%2C-MA%29-MA"
                  "/1458999400/": fixture("successfactors_job.html")}
        c, fake, _ = client(routes)
        res = CareersSiteReader(c).list("jobs.hooli.example", Validators())
        by_id = {j.native_id: j for j in res.jobs}
        self.assertEqual(by_id["1458999400"].posted_on, "2026-12-15")
        self.assertTrue(by_id["1458916400"].rough)  # Costa Rica: no page
        self.assertEqual(fake.unrouted, [])

    def test_a_sitemap_of_numbers_only_is_an_error_never_an_empty_board(self):
        routes = {"https://careers.vandelay.example/robots.txt": status(404),
                  "https://careers.vandelay.example/sitemap.xml": fixture("idonly_sitemap.xml")}
        c, _, _ = client(routes)
        res = CareersSiteReader(c).list("careers.vandelay.example", Validators())
        self.assertEqual(res.result, "error")
        self.assertIn("by number only", res.error)

    def test_unknown_addresses_are_an_error_never_an_empty_board(self):
        body = b'<urlset><url><loc>https://careers.vandelay.example/about</loc></url></urlset>'
        routes = {"https://careers.vandelay.example/robots.txt": status(404),
                  "https://careers.vandelay.example/sitemap.xml": Response(200, "", body, {})}
        c, _, _ = client(routes)
        self.assertEqual(CareersSiteReader(c).list("careers.vandelay.example", Validators()).result, "error")

    def test_a_careers_site_that_moved_to_another_host_is_read_there(self):
        # Paramount and Volkswagen, 2026-12-26: the old host's sitemap forwards to the new host's, whose jobs carry
        # the new host. A link to any other host is still not a job of this site.
        new = "https://careers.new.example"
        body = (f'<urlset><url><loc>{new}/job/New-York-Sales-Lead-NY-10036/1385076300/</loc></url>'
                f'<url><loc>https://elsewhere.example/job/New-York-Sales-Lead-NY-10036/1385076301/</loc></url></urlset>')
        routes = {"https://careers.old.example/robots.txt": status(404),
                  "https://careers.old.example/sitemap.xml": Response(301, "", b"", {"location": f"{new}/xml/sitemap.xml"}),
                  f"{new}/robots.txt": status(404),
                  f"{new}/xml/sitemap.xml": Response(200, f"{new}/xml/sitemap.xml", body.encode(), {})}
        c, fake, _ = client(routes)
        res = CareersSiteReader(c).list("careers.old.example", Validators())
        self.assertEqual((res.result, [j.native_id for j in res.jobs]), ("ok", ["1385076300"]))
        self.assertEqual(fake.unrouted, [])

    def test_jobvite_list_and_pages(self):
        routes = {"https://jobs.jobvite.com/robots.txt": status(404),
                  "https://jobs.jobvite.com/acme/jobs": fixture("jobvite_list.html"),
                  "https://jobs.jobvite.com/acme/job/ogcSAfwE": fixture("jobvite_job.html"),
                  "https://jobs.jobvite.com/acme/job/oA7SAfwT": fixture("jobvite_job.html")}
        c, fake, _ = client(routes, reader="jobvite")
        res = JobviteReader(c).list("acme", Validators())
        self.assertEqual(res.result, "ok")
        by_id = {j.native_id: j for j in res.jobs}
        self.assertEqual(len(by_id), 4)
        self.assertIn("distributed systems", by_id["ogcSAfwE"].body)
        self.assertFalse(by_id["oSHaBfw4"].rough)  # a list page title is the real title
        self.assertEqual(fake.unrouted, [])


if __name__ == "__main__":
    unittest.main()
