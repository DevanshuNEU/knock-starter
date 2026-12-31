"""The Workday canary and tiered weekly sweep (job plan step 3, 2026-12-22), walked through on a fake clock.

Nothing here touches the network: `FakeWorkday` answers as Workday would, a data center at a time good, refusing with
a managed challenge (429 and `cf-mitigated`), or failing. The clock is the run's `now_fn`; each step is one tick.
"""
import dataclasses
import json
import unittest
import urllib.parse
from datetime import datetime, timezone

from outreach.crawl.cadence import add_seconds, due_boards
from outreach.crawl.config import CONFIG_PATH, load_crawl_config, workday_dc
from outreach.crawl.polite import HostGated, HostTripped, PoliteClient, gate_pass
from outreach.crawl.sweep import (
    COOKIE_KEY, Cookies, Gate, dry_run, gate_times, gate_views, load_gates, partial_sitemap, run_sweep, sweep_boards)
from outreach.crawl.wdlog import WorkdayLog, flush, flush_client, kind_of
from outreach.net import Response, UrllibClient
from outreach.rules import ruleset_version
from outreach.store import start_job
from tests import apiseed as s
from tests.storetest import fresh_store

UTC = timezone.utc
JAN6 = "2027-01-06T00:00:00Z"
NV = "nvidia.wd5/NVIDIAExternalCareerSite"
HPE = "hpe.wd5/Jobsathpe"
CISCO = "cisco.wd1/Cisco_Careers"
GLOBEX = "globex.wd12/External"


def t(day: int, hour: float = 0) -> str:
    """Jan `day`, 2027, at `hour` UTC."""
    return add_seconds(JAN6, round((day - 6) * 86400 + hour * 3600))


def nid(n: int, title: str = "Software Engineer", place: str = "US-CA-Santa-Clara") -> str:
    return f"/job/{place}/{title.replace(' ', '-')}_JR{n}"


def job(n: int, title: str, place: str = "US-CA-Santa-Clara") -> tuple[str, str]:
    """A job as Workday lists it: its native id (which carries the title and place) and its title."""
    return nid(n, title, place), title


class FakeWorkday:
    """Workday as the sweep sees it. `mode[dc]`: good, refuse (429 with a managed challenge), mitigated (a 200 with a
    cf-mitigated header), or down (a 500). `jobs[token]`: its open jobs, newest first, as (native id, title)."""

    def __init__(self, case):
        self.case = case
        self.mode: dict[str, str] = {}
        self.jobs: dict[str, list[tuple[str, str]]] = {}
        self.sitemap_cap: dict[str, int] = {}
        self.sent: list[tuple[str, str, str, dict]] = []  # (when, method, url, headers)

    def _answer(self, method, url, headers):
        self.sent.append((self.case.now, method, url, dict(headers or {})))
        parts = url.split("/")
        host = parts[2]
        dc = workday_dc(host)
        mode = self.mode.get(dc, "good")
        ray = {"cf-ray": f"ray{len(self.sent)}-EWR", "server": "cloudflare"}
        if mode == "refuse":
            return Response(429, url, b"<html><title>Just a moment...</title></html>",
                            {**ray, "cf-mitigated": "challenge"})
        if mode == "down":
            return Response(500, url, b"", ray)
        extra = {"cf-mitigated": "challenge"} if mode == "mitigated" else {}
        tenant, _ = host.split(".")[:2]
        path = "/" + "/".join(parts[3:])
        if path == "/robots.txt":
            return Response(200, url, b"User-agent: *\nDisallow: /refreshFacet/\n",
                            {**ray, **extra, "set-cookie": "__cf_bm=abc; Path=/; Max-Age=1800\n_cfuvid=uv1; Path=/"})
        site = parts[3] if not path.startswith("/wday/") else parts[6]
        token = f"{tenant}.{dc}/{site}"
        jobs = self.jobs.get(token, [])
        if method == "POST":
            page = [{"externalPath": n, "title": title, "locationsText": "Santa Clara, CA", "postedOn": "Posted Today"}
                    for n, title in jobs[:20]]
            return Response(200, url, json.dumps({"total": len(jobs), "jobPostings": page}).encode(), {**ray, **extra})
        if path.lower().endswith("/sitemap.xml"):
            listed = jobs[:self.sitemap_cap.get(token, len(jobs))]
            locs = "".join(f"<url><loc>https://{host}/{site}{n}</loc></url>" for n, _ in listed)
            return Response(200, url, f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{locs}</urlset>'
                            .encode(), {**ray, **extra})
        info = {"jobPostingInfo": {"jobDescription": "<p>Build GPU software. 2 years of experience.</p>",
                                   "location": "Santa Clara, CA"}}
        return Response(200, url, json.dumps(info).encode(), {**ray, **extra})

    def get(self, url, headers=None, *, follow_redirects=False, max_bytes=None):
        return self._answer("GET", url, headers)

    def post(self, url, body, headers=None):
        return self._answer("POST", url, headers)

    def download(self, url, dest, headers=None):
        raise AssertionError("no download")

    def to(self, dc: str) -> list[tuple[str, str, str]]:
        return [(when, m, u) for when, m, u, _ in self.sent if workday_dc(u.split("/")[2]) == dc]


class SweepCase(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_store()
        self.addCleanup(self.conn.close)
        self.cfg = load_crawl_config()  # the shipped switch, dates and data centers
        self.web = FakeWorkday(self)
        self.now = t(5)
        self.run_id = start_job(self.conn, "read_boards", ruleset_version())
        self.boards: dict[str, int] = {}

    def board(self, token: str, name: str, fitting: int = 0, *, jobs=()) -> int:
        company = s.company(self.conn, name)
        bid = s.board(self.conn, company, ats="workday", token=token)
        self.boards[token] = bid
        for i in range(fitting):  # fitting jobs first seen last month: tier A
            self.posting(bid, nid(900 + i + 100 * bid), "Software Engineer", first_seen=t(-20))
        self.web.jobs[token] = list(jobs)
        return bid

    def posting(self, board_id: int, native: str, title: str, *, first_seen: str, fits: bool = True) -> int:
        token, company = self.conn.execute("SELECT token, company_id FROM board WHERE board_id = ?",
                                           (board_id,)).fetchone()
        pid = self.conn.execute(
            "INSERT INTO posting(company_id, board_id, source_key, title, location, url, first_seen_at, last_seen_at) "
            "VALUES (?, ?, ?, ?, 'Santa Clara, CA', ?, ?, ?)",
            (company, board_id, f"workday:{token}:{native}", title, f"https://x.example{native}", first_seen,
             first_seen)).lastrowid
        s.decision(self.conn, pid, **({} if fits else {"lane": "not_engineering", "level_ok": 0}))
        return pid

    def step(self, at: str | None = None, cfg=None):
        if at is not None:
            self.now = at
        return run_sweep(self.conn, self.web, cfg=cfg or self.cfg, run_id=self.run_id, now_fn=lambda: self.now,
                         sleep=lambda s: None)

    def walk(self, start: str, end: str, every_s: int = 300, cfg=None) -> None:
        at = start
        while at < end:
            self.step(at, cfg)
            at = add_seconds(at, every_s)

    def gate(self, dc: str = "wd5") -> Gate:
        return load_gates(self.conn).get(dc, Gate())

    def view(self, dc: str = "wd5"):
        return next(v for v in gate_views(self.conn, self.now, self.cfg) if v.dc == dc)

    def open_dc(self, dc: str = "wd5", at: str | None = None) -> None:
        gates = load_gates(self.conn)
        gates[dc] = Gate(phase="open", opened_at=at or t(8, 1))
        self.conn.execute("INSERT INTO pipeline_meta(key, value) VALUES ('workday_gate', ?) ON CONFLICT(key) DO "
                          "UPDATE SET value = excluded.value",
                          (json.dumps({k: dataclasses.asdict(v) for k, v in gates.items()}),))

    def items(self):
        return self.conn.execute("SELECT * FROM review_item WHERE evidence_key LIKE 'workday-gave-up:%'").fetchall()


class ShippedTests(unittest.TestCase):
    def test_shipped_off_until_the_quiet_period_ends_then_on_by_itself(self):
        cfg = load_crawl_config()
        gate = cfg.workday_gate
        self.assertEqual(gate.gated, ("wd5", "wd1", "wd3", "wd103", "wd115"))
        self.assertEqual(gate.enabled, datetime(2027, 1, 6, tzinfo=UTC))
        self.assertEqual(gate.canary_from, cfg.quiet_until["myworkdayjobs.com"])
        self.assertEqual([d.isoformat() for d in gate.give_up_days], ["2027-01-06", "2027-01-13", "2027-01-20"])
        self.assertEqual((gate.canary_gap_s, gate.canary_days, gate.shut_h, gate.gap_s, gate.week_cap),
                         (3600, 3, (24, 48, 168), 1200, 400))
        self.assertEqual((gate.fit_days, gate.tier_a_days, gate.tier_b_days, gate.known_in_a_row), (90, 7, 28, 5))
        self.assertFalse(gate.on(datetime(2027, 1, 5, 23, 59, tzinfo=UTC)))
        self.assertTrue(gate.on(datetime(2027, 1, 6, tzinfo=UTC)))
        self.assertFalse(dataclasses.replace(gate, enabled=False).on(datetime(2027, 2, 1, tzinfo=UTC)))

    def test_only_the_five_refusing_data_centers_are_gated(self):
        cfg = load_crawl_config()
        for host in ("nvidia.wd5.myworkdayjobs.com", "x.wd1.myworkdayjobs.com", "y.wd3.myworkdayjobs.com",
                     "z.wd103.myworkdayjobs.com", "q.wd115.myworkdayjobs.com"):
            self.assertIsNotNone(cfg.gated_dc(host), host)
        for host in ("globex.wd12.myworkdayjobs.com", "nc.wd108.myworkdayjobs.com", "a.wd501.myworkdayjobs.com",
                     "b.wd504.myworkdayjobs.com", "c.wd51.myworkdayjobs.com", "boards-api.greenhouse.io"):
            self.assertIsNone(cfg.gated_dc(host), host)

    def load(self, table: str):
        import tempfile
        from pathlib import Path
        text = CONFIG_PATH.read_text(encoding="utf-8")
        head, _, rest = text.partition("[workday_sweep]")
        rest = rest[rest.index("\n[") + 1:]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.toml"
            p.write_text(head + table + "\n" + rest, encoding="utf-8")
            return load_crawl_config(p)

    def test_the_table_is_required_and_checked(self):
        with self.assertRaisesRegex(KeyError, "workday_sweep"):
            self.load("")
        good = CONFIG_PATH.read_text(encoding="utf-8").split("[workday_sweep]")[1].split("\n[")[0]
        for bad, word in (("enabled = 2027-01-06T00:00:00\n", "enabled"), ('gated = ["wd5", "x1"]\n', "gated"),
                          ("shut_h = [48, 24]\n", "shut_h"), ("give_up_days = [2027-01-05]\n", "give_up_days"),
                          ("canary_gap_s = 60\n", "canary_gap_s")):
            key = bad.split(" ")[0]
            table = "[workday_sweep]\n" + "\n".join(line for line in good.splitlines()
                                                   if not line.startswith(key + " ")) + "\n" + bad
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, word):
                self.load(table)
        self.assertTrue(self.load("[workday_sweep]" + good.replace("enabled = 2027-01-06T00:00:00Z",
                                                                   "enabled = false")).workday_gate.enabled is False)


class GatedClientTests(unittest.TestCase):
    """Nothing but the canary and the sweep reaches a gated data center, even with no [quiet_until] line left."""

    def test_the_polite_client_refuses_a_gated_data_center_outside_the_pass(self):
        cfg = dataclasses.replace(load_crawl_config(), quiet_until={})
        web = FakeWorkday(type("C", (), {"now": JAN6})())
        polite = PoliteClient(web, cfg, clock=lambda: 0.0, sleep=lambda s: None,
                              wall=lambda: datetime(2027, 2, 1, tzinfo=UTC))
        with self.assertRaises(HostGated) as e:
            polite.get("https://nvidia.wd5.myworkdayjobs.com/robots.txt")
        self.assertIsInstance(e.exception, HostTripped)
        with gate_pass("wd1", "canary"), self.assertRaises(HostGated):  # a pass is for its own data center only
            polite.get("https://nvidia.wd5.myworkdayjobs.com/robots.txt")
        self.assertEqual(web.sent, [])
        with gate_pass("wd5", "canary"):
            polite.get("https://nvidia.wd5.myworkdayjobs.com/robots.txt")
        polite.get("https://globex.wd12.myworkdayjobs.com/robots.txt")  # never refused: read as any site
        self.assertEqual(len(web.sent), 2)
        self.assertEqual(polite.trips(), {})
        rows = polite.workday_log.take()
        self.assertEqual([(r.dc, r.who, r.kind, r.status) for r in rows],
                         [("wd5", "canary", "robots", 200), ("wd12", "crawler", "robots", 200)])
        self.assertTrue(rows[0].cf_ray.startswith("ray"))


class TickTests(unittest.TestCase):
    """The normal tick, after the quiet period: wd12 is read again, wd5 is never even selected."""

    def test_due_boards_never_lists_a_gated_board(self):
        conn = fresh_store()
        self.addCleanup(conn.close)
        cfg = dataclasses.replace(load_crawl_config(), quiet_until={})
        company = s.company(conn, "NVIDIA")
        wd5 = s.board(conn, company, ats="workday", token=NV)
        wd12 = s.board(conn, company, ats="workday", token=GLOBEX)
        due = due_boards(conn, t(10), supported={"workday"}, plan_ids=(), cfg=cfg, limit=50)
        self.assertEqual([b.board_id for b in due], [wd12])
        free = dataclasses.replace(cfg, workday_gate=dataclasses.replace(cfg.workday_gate, gated=()))
        self.assertEqual(sorted(b.board_id for b in due_boards(conn, t(10), supported={"workday"}, plan_ids=(),
                                                               cfg=free, limit=50)), sorted([wd5, wd12]))

    def test_the_tick_reads_wd12_and_sends_wd5_nothing_and_logs_each_request(self):
        from tests.fakes import FakeClient, json_response
        from tests.test_crawl_tick import TickCase

        class Case(TickCase):
            def runTest(self):
                pass
        case = Case()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.board(NV, ats="workday")
        case.board(GLOBEX, ats="workday")
        url = "https://globex.wd12.myworkdayjobs.com/wday/cxs/globex/External/jobs"
        robots = "https://nvidia.wd5.myworkdayjobs.com/robots.txt"
        report = case.tick({("POST", url): json_response({"total": 0, "jobPostings": []}),
                            robots: Response(200, robots, b"User-agent: *\n", {"cf-ray": "r9"})}, now_fn=lambda: t(10))
        # The tick's own pass read wd12; wd5 got only the canary's robots.txt, through the sweep's own client.
        self.assertEqual(case.client.requests, [url, robots])
        self.assertEqual((report.sweep["on"], report.sweep["requests"]), (True, 1))
        rows = case.conn.execute("SELECT dc, who, kind, method, status, cf_ray FROM workday_request").fetchall()
        self.assertEqual(sorted(tuple(r) for r in rows), [("wd12", "crawler", "list", "POST", 200, ""),
                                                          ("wd5", "canary", "robots", "GET", 200, "r9")])


class ClosedTests(SweepCase):
    def test_nothing_is_sent_before_the_quiet_period_ends(self):
        self.board(NV, "NVIDIA", fitting=3)
        self.walk(t(5), t(6))
        self.assertEqual(self.web.sent, [])
        self.assertEqual((self.view().state, self.view().until), ("closed", JAN6))

    def test_the_switch_off_sends_nothing_ever(self):
        self.board(NV, "NVIDIA", fitting=3)
        off = dataclasses.replace(self.cfg, workday_gate=dataclasses.replace(self.cfg.workday_gate, enabled=False))
        self.walk(t(6), t(9), cfg=off)
        self.assertEqual(self.web.sent, [])
        self.assertEqual(gate_views(self.conn, t(9), off)[0].state, "closed")
        self.assertIsNone(gate_views(self.conn, t(9), off)[0].until)


class CanaryTests(SweepCase):
    def setUp(self):
        super().setUp()
        self.board(HPE, "HPE", fitting=1, jobs=[job(1, "Software Engineer")])
        self.best = self.board(NV, "NVIDIA", fitting=4, jobs=[job(i, "Software Engineer") for i in range(1, 4)])

    def test_three_good_days_open_the_data_center(self):
        self.walk(t(6), t(6, 23))
        robots = "https://nvidia.wd5.myworkdayjobs.com/robots.txt"
        jobs = "https://nvidia.wd5.myworkdayjobs.com/wday/cxs/nvidia/NVIDIAExternalCareerSite/jobs"
        self.assertEqual(self.web.to("wd5"), [(t(6), "GET", robots), (t(6, 1), "POST", jobs)])  # best board only
        self.assertEqual((self.view().state, self.view().good_days), ("canary", 1))
        self.walk(t(7), t(8, 1.1))
        self.assertEqual([w for w, _, _ in self.web.to("wd5")], [t(6), t(6, 1), t(7), t(7, 1), t(8), t(8, 1)])
        self.assertEqual(self.view().state, "open")
        self.assertEqual(self.gate().opened_at, t(8, 1))
        # The canary's list page was a real read: its jobs are stored, and nothing was closed.
        self.assertEqual(self.conn.execute("SELECT count(*) FROM posting WHERE board_id = ? AND closed_at IS NULL",
                                           (self.best,)).fetchone()[0], 4 + 3)

    def test_the_canary_runs_per_data_center_in_order(self):
        self.board(CISCO, "Cisco", fitting=1)
        self.step(t(6))
        firsts = [u for _, _, u, _ in self.web.sent]
        self.assertEqual(firsts, ["https://nvidia.wd5.myworkdayjobs.com/robots.txt",
                                  "https://cisco.wd1.myworkdayjobs.com/robots.txt"])

    def test_a_failed_round_is_not_tried_again_the_same_day(self):
        self.web.mode["wd5"] = "down"
        self.walk(t(6), t(7))
        self.assertEqual(len(self.web.to("wd5")), 1)  # robots.txt answered 500: failed, no shut, tomorrow again
        self.assertEqual(self.view().state, "canary")
        self.web.mode["wd5"] = "good"
        self.walk(t(7), t(7, 2))
        self.assertEqual(len(self.web.to("wd5")), 3)
        self.assertEqual(self.view().good_days, 1)

    def test_the_list_page_waits_an_hour_after_robots(self):
        self.walk(t(6), t(6, 0.99), every_s=60)
        self.assertEqual(len(self.web.to("wd5")), 1)
        self.step(t(6, 1))
        self.assertEqual(len(self.web.to("wd5")), 2)

    def test_robots_and_the_list_page_carry_the_hosts_cookies(self):
        self.walk(t(6), t(6, 1.1))
        robots, page = [h for _, _, _, h in self.web.sent]
        self.assertNotIn("Cookie", robots)
        self.assertEqual(page["Cookie"], "_cfuvid=uv1")  # __cf_bm lived 30 minutes; _cfuvid is a session cookie
        self.assertEqual(page["User-Agent"], self.cfg.user_agent)
        self.assertIn("nvidia.wd5.myworkdayjobs.com", json.loads(self.conn.execute(
            "SELECT value FROM pipeline_meta WHERE key = ?", (COOKIE_KEY,)).fetchone()[0]))

    def test_every_request_is_logged_with_cloudflares_headers(self):
        self.web.mode["wd5"] = "refuse"
        self.step(t(6))
        row = self.conn.execute("SELECT * FROM workday_request").fetchone()
        self.assertEqual((row["at"], row["dc"], row["host"], row["kind"], row["status"], row["cf_mitigated"],
                          row["who"]), (t(6), "wd5", "nvidia.wd5.myworkdayjobs.com", "robots", 429, "challenge",
                                        "canary"))
        self.assertTrue(row["cf_ray"].endswith("-EWR"))


class ShutTests(SweepCase):
    def setUp(self):
        super().setUp()
        self.board(NV, "NVIDIA", fitting=4, jobs=[job(1, "Software Engineer")])
        self.board(HPE, "HPE", fitting=2, jobs=[job(2, "Software Engineer")])

    def test_refusals_shut_24_then_48_hours_then_7_days_and_no_other_board_is_asked(self):
        self.web.mode["wd5"] = "refuse"
        self.walk(t(6), t(18))
        sent = self.web.to("wd5")
        self.assertEqual([w for w, _, _ in sent], [t(6), t(7), t(9), t(16)])
        self.assertTrue(all(u.endswith("/robots.txt") and "nvidia" in u for _, _, u in sent))
        self.assertEqual((self.view().state, self.view().until), ("shut", t(23)))

    def test_a_200_with_cf_mitigated_is_a_refusal(self):
        self.web.mode["wd5"] = "mitigated"
        self.step(t(6))
        self.assertEqual((self.view().state, self.view().until), ("shut", t(7)))

    def test_a_refusal_on_the_list_page_shuts_too_and_the_good_days_start_over(self):
        self.walk(t(6), t(7, 2))  # two good days
        self.assertEqual(self.view().good_days, 2)
        self.step(t(8))
        self.web.mode["wd5"] = "refuse"
        self.step(t(8, 1))
        self.assertEqual((self.view().state, self.view().until), ("shut", t(9, 1)))
        self.web.mode["wd5"] = "good"
        self.walk(t(9, 1), t(9, 3))
        self.assertEqual((self.view().state, self.view().good_days), ("canary", 1))

    def test_an_open_data_center_shut_by_a_refusal_goes_back_to_the_canary(self):
        self.open_dc()
        self.web.mode["wd5"] = "refuse"
        self.step(t(8, 2))
        self.assertEqual((self.view().state, self.view().until), ("shut", t(9, 2)))
        self.web.mode["wd5"] = "good"
        self.step(t(9, 2))
        self.assertTrue(self.web.to("wd5")[-1][2].endswith("/robots.txt"))
        self.assertEqual(self.view().state, "canary")


class TimesTests(SweepCase):
    """The times the Broken card counts down to come from the gate's own state, and the sweep then keeps them."""

    def setUp(self):
        super().setUp()
        self.board(NV, "NVIDIA", fitting=4, jobs=[job(1, "Software Engineer")])

    def times(self, at):
        got = gate_times(self.gate(), "wd5", self.cfg, at)
        return got.next_at, got.jobs_at, got.opens_at, got.gives_up_at

    def test_before_the_test_each_time_is_when_the_sweep_really_does_it(self):
        self.assertEqual(self.times(t(5)), (JAN6, t(6, 1), t(8, 1), None))
        self.walk(t(5), t(8, 1.1))
        sent = [w for w, _, _ in self.web.to("wd5")]
        self.assertEqual((sent[0], sent[1], self.gate().opened_at), (JAN6, t(6, 1), t(8, 1)))

    def test_every_answer_moves_the_times_and_the_sweep_keeps_them(self):
        self.step(t(6))
        self.assertEqual(self.times(t(6, 0.5)), (t(6, 1), t(6, 1), t(8, 1), None))
        self.step(t(6, 1))
        self.assertEqual(self.times(t(6, 5)), (t(7), t(7, 1), t(8, 1), None))
        self.web.mode["wd5"] = "down"
        self.step(t(7))
        self.assertEqual(self.times(t(7, 2)), (t(8), t(8, 1), t(9, 1), None))
        self.assertIs(self.view().last_good, False)
        self.web.mode["wd5"] = "good"
        self.walk(t(7, 2), t(9, 1.1))
        self.assertEqual(self.gate().opened_at, t(9, 1))

    def test_a_round_past_midnight_counts_for_the_day_its_list_page_answers(self):
        self.step(t(6, 23.5))
        self.assertEqual(self.times(t(6, 23.6)), (t(7, 0.5), t(7, 0.5), t(9, 1), None))
        self.walk(t(6, 23.6), t(9, 1.1))
        self.assertEqual(self.gate().opened_at[:13], t(9, 1)[:13])

    def test_a_refusal_waits_until_it_is_no_longer_shut_and_starts_the_good_days_over(self):
        self.walk(t(6), t(7, 2))
        self.web.mode["wd5"] = "refuse"
        self.step(t(8))
        self.assertEqual(self.times(t(8, 1)), (t(9), t(9, 1), t(11, 1), None))
        self.assertEqual(self.times(t(9, 3))[0], t(9, 3))  # overdue is due now, never a time gone by

    def test_when_the_give_up_day_comes_before_the_next_try_there_is_no_next_try(self):
        self.web.mode["wd5"] = "refuse"
        self.walk(t(6), t(16, 1), every_s=1800)
        self.assertEqual(self.times(t(16, 1)), (None, None, None, t(21)))
        self.walk(t(16, 1), t(21, 1), every_s=1800)
        self.assertEqual(self.gate().gave_up_at, t(21))
        self.assertEqual(self.times(t(22)), (None, None, None, None))

    def test_open_asks_every_gap_and_off_has_no_time(self):
        self.open_dc()
        self.step(t(8, 2))
        self.assertEqual(self.times(t(8, 2.1)), (add_seconds(t(8, 2), 1200), None, None, None))
        off = dataclasses.replace(self.cfg, workday_gate=dataclasses.replace(self.cfg.workday_gate, enabled=False))
        self.assertIsNone(gate_times(Gate(), "wd5", off, t(9)).next_at)

    def test_the_quiet_period_holds_the_test_back_when_it_ends_later(self):
        later = dataclasses.replace(self.cfg, quiet_until={"myworkdayjobs.com": datetime(2027, 1, 9, tzinfo=UTC)})
        self.assertEqual(gate_times(Gate(), "wd5", later, t(5)).next_at, t(9))
        self.assertEqual(gate_times(Gate(), "wd5", later, t(7)).next_at, t(9))


class GiveUpTests(SweepCase):
    def setUp(self):
        super().setUp()
        self.board(NV, "NVIDIA", fitting=4)
        self.board(HPE, "HPE", fitting=0)
        self.web.mode["wd5"] = "refuse"

    def test_failing_on_days_15_22_and_29_gives_up_for_good_with_one_note(self):
        self.walk(t(6), t(20, 23), every_s=1800)
        self.assertEqual(self.view().state, "shut")  # day 29 is not over yet
        self.assertEqual(self.items(), [])
        self.walk(t(21), t(40), every_s=1800)
        self.assertEqual(self.view().state, "given_up")
        self.assertEqual([w for w, _, _ in self.web.to("wd5")], [t(6), t(7), t(9), t(16)])
        item, = self.items()
        self.assertEqual((item["kind"], item["state"], item["raised_by"]), ("flagged", "open", "crawler"))
        self.assertIn("Job alerts carry them", item["reason"])
        self.assertIn("NVIDIA", item["reason"])
        self.assertEqual(self.gate().gave_up_at, t(21))

    def test_a_good_answer_before_the_next_give_up_day_keeps_it_trying(self):
        self.walk(t(6), t(6, 23), every_s=1800)  # day 15 fails
        self.web.mode["wd5"] = "good"
        self.walk(t(7), t(21, 1), every_s=1800)  # good from Jan 7: open by day 22
        self.assertEqual(self.gate().checks, {"2027-01-06": True, "2027-01-13": False, "2027-01-20": False})
        self.assertEqual(self.view().state, "open")
        self.assertEqual(self.items(), [])

    def test_only_the_failing_data_center_gives_up(self):
        self.board(CISCO, "Cisco", fitting=1, jobs=[job(5, "Software Engineer")])
        self.walk(t(6), t(21, 1), every_s=1800)
        states = {v.dc: v.state for v in gate_views(self.conn, t(21, 1), self.cfg)}
        self.assertEqual((states["wd5"], states["wd1"]), ("given_up", "open"))


class SweepTests(SweepCase):
    def setUp(self):
        super().setUp()
        self.nv = self.board(NV, "NVIDIA", fitting=1)
        self.open_dc()

    def test_one_request_every_20_minutes_and_none_past_the_weekly_cap(self):
        for i in range(6):
            self.board(f"t{i}.wd5/External", f"T{i}", fitting=1, jobs=[job(50 + i, "Sales Director")])
        self.walk(t(8, 2), t(8, 4))
        whens = [w for w, _, _ in self.web.to("wd5")]
        self.assertEqual(whens, [t(8, 2), t(8, 2 + 1 / 3), t(8, 2 + 2 / 3), t(8, 3), t(8, 3 + 1 / 3),
                                 t(8, 3 + 2 / 3)])
        self.conn.executemany("INSERT INTO workday_request(at, dc, host, method, kind, who) "
                              "VALUES (?, 'wd5', 'x.wd5.myworkdayjobs.com', 'GET', 'sitemap', 'sweep')",
                              [(t(8, 1),)] * 400)
        self.walk(t(8, 5), t(8, 7))
        self.assertEqual(len(self.web.to("wd5")), 6)
        self.walk(t(15, 2), t(15, 3))  # a week on, the 400 have aged out
        self.assertGreater(len(self.web.to("wd5")), 6)

    def test_a_whole_sitemap_is_one_request_and_closes_what_it_no_longer_lists(self):
        gone = self.posting(self.nv, nid(7), "Software Engineer", first_seen=t(-30))
        self.web.jobs[NV] = [job(1, "Software Engineer"), job(2, "Sales Director")]
        self.step(t(8, 2))
        (_, method, url), = self.web.to("wd5")
        self.assertEqual((method, url), ("GET", "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/"
                                                "siteMap.xml"))
        self.assertIsNotNone(self.conn.execute("SELECT closed_at FROM posting WHERE posting_id = ?",
                                               (gone,)).fetchone()[0])

    def test_job_texts_only_for_plausible_new_jobs_one_per_turn(self):
        self.web.jobs[NV] = [job(1, "Software Engineer"), job(2, "Software Engineer", "IND-Bangalore"),
                             job(3, "Sales Director"), job(4, "Backend Engineer")]
        self.walk(t(8, 2), t(8, 3.5))
        urls = [u for _, _, u in self.web.to("wd5")]
        self.assertTrue(urls[0].endswith("siteMap.xml"))
        details = sorted(u.rsplit("/", 1)[1] for u in urls[1:])
        self.assertEqual(details, ["Backend-Engineer_JR4", "Software-Engineer_JR1"])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM posting_body").fetchone()[0], 2)

    def test_a_partial_sitemap_falls_back_to_the_list_page_and_closes_nothing(self):
        old = self.posting(self.nv, nid(999), "Software Engineer", first_seen=t(-30))
        self.web.jobs[NV] = [job(i, "Sales Director") for i in range(1, 131)]
        self.web.sitemap_cap[NV] = 100  # a round cap: maybe cut short
        self.walk(t(8, 2), t(8, 2.5))
        sent = self.web.to("wd5")
        self.assertEqual([m for _, m, _ in sent], ["GET", "POST"])
        self.assertIsNone(self.conn.execute("SELECT closed_at FROM posting WHERE posting_id = ?", (old,)).fetchone()[0])
        self.assertEqual(self.gate().totals[str(self.nv)], 130)

    def test_the_list_page_stops_at_five_known_jobs_in_a_row(self):
        known = [nid(i, "Sales Director") for i in range(10, 16)]
        for n in known:
            self.posting(self.nv, n, "Sales Director", first_seen=t(-30))
        page = [job(1, "Sales Director")] + [(n, "Sales Director") for n in known] + [job(2, "Sales Director")]
        self.web.jobs[NV] = page
        self.web.sitemap_cap[NV] = 0  # an empty sitemap: the list page is next
        self.walk(t(8, 2), t(8, 2.5))
        self.assertEqual([m for _, m, _ in self.web.to("wd5")], ["GET", "POST"])
        ids = {r[0].rsplit(":", 1)[1] for r in self.conn.execute(
            "SELECT source_key FROM posting WHERE board_id = ?", (self.nv,))}
        self.assertIn(nid(1, "Sales Director"), ids)
        self.assertNotIn(nid(2, "Sales Director"), ids)  # past five known in a row

    def test_tier_a_every_week_tier_b_every_four_weeks(self):
        self.web.jobs[NV] = [job(1, "Sales Director")]
        b = self.board(HPE, "HPE", fitting=0, jobs=[job(2, "Sales Director")])
        self.walk(t(8, 2), t(8, 3))
        self.assertEqual(len(self.web.to("wd5")), 2)  # each board once
        self.walk(t(14, 3), t(14, 5))
        self.assertEqual(len(self.web.to("wd5")), 2)  # nothing due before a week
        self.walk(t(15, 3), t(15, 5))
        self.assertEqual(len(self.web.to("wd5")), 3)  # tier A again, tier B not yet
        self.assertEqual(self.conn.execute("SELECT last_read_at FROM board WHERE board_id = ?", (b,)).fetchone()[0],
                         t(8, 2 + 1 / 3))

    def test_a_board_refused_before_the_quiet_period_is_due_from_its_last_good_read(self):
        b = self.board(HPE, "HPE", fitting=0, jobs=[job(2, "Sales Director")])
        self.conn.execute("UPDATE board SET last_read = 'error', error_streak = 1, streak_since = ?2, "
                          "last_read_at = ?2, last_good_read_at = ?3 WHERE board_id = ?1", (b, t(-15), t(-60)))
        # Refused Dec 22, last good in November: due as soon as the data center opens.
        self.walk(t(8, 2), t(8, 3))
        self.assertIn(b, self.read_boards())

    def test_a_board_tried_in_the_last_day_waits_a_day(self):
        b = self.board(HPE, "HPE", fitting=0, jobs=[job(2, "Sales Director")])
        self.conn.execute("UPDATE board SET last_read = 'error', error_streak = 1, streak_since = ?2, "
                          "last_read_at = ?2, last_good_read_at = NULL WHERE board_id = ?1", (b, t(7, 20)))
        self.walk(t(8, 2), t(8, 3))
        self.assertNotIn(b, self.read_boards())
        self.walk(t(8, 20), t(8, 21))
        self.assertIn(b, self.read_boards())

    def read_boards(self) -> set[int]:
        """The boards whose sitemap the sweep asked for."""
        by_site = {token.split("/")[1]: bid for token, bid in self.boards.items()}
        return {by_site[urllib.parse.urlsplit(u).path.split("/")[1]] for _, _, u in self.web.to("wd5")
                if u.endswith("/siteMap.xml")}


class TierTests(SweepCase):
    def test_tiers_come_from_the_store_read_only(self):
        a = self.board(NV, "NVIDIA", fitting=3)
        b = self.board(HPE, "HPE", fitting=0)
        stale = self.board("old.wd5/External", "Old", fitting=0)
        self.posting(stale, nid(1), "Software Engineer", first_seen=t(-120))  # fitting, but over 90 days ago
        other = self.board("x.wd5/External", "Sales", fitting=0)
        self.posting(other, nid(2), "Sales Director", first_seen=t(-1), fits=False)
        self.board(GLOBEX, "Globex", fitting=2)  # wd12: not gated, not the sweep's
        before = self.conn.total_changes
        tiers = sweep_boards(self.conn, t(6), self.cfg)
        self.assertEqual(self.conn.total_changes, before)
        self.assertEqual(list(tiers), ["wd5"])
        self.assertEqual([(x.board_id, x.tier, x.fitting) for x in tiers["wd5"]],
                         [(a, "A", 3), (b, "B", 0), (stale, "B", 0), (other, "B", 0)])
        view = self.view()
        self.assertEqual((view.boards, view.tier_a), (4, 1))


class CookieTests(unittest.TestCase):
    def test_each_host_keeps_its_own_cookies_until_they_expire(self):
        jar = Cookies()
        jar.take("a.wd5.myworkdayjobs.com", "__cf_bm=x1; Path=/; Max-Age=1800; HttpOnly\n_cfuvid=u1; Path=/", JAN6)
        jar.take("a.wd5.myworkdayjobs.com", "gone=1; Max-Age=0", JAN6)
        self.assertEqual(jar.header("a.wd5.myworkdayjobs.com", JAN6), "__cf_bm=x1; _cfuvid=u1")
        self.assertEqual(jar.header("b.wd5.myworkdayjobs.com", JAN6), "")
        self.assertEqual(jar.header("a.wd5.myworkdayjobs.com", t(6, 1)), "_cfuvid=u1")
        self.assertEqual(jar.header("a.wd5.myworkdayjobs.com", t(7, 1)), "")
        jar.take("a.wd5.myworkdayjobs.com", "c=1; Expires=Wed, 06 Jan 2027 00:10:00 GMT", JAN6)
        self.assertEqual(jar.header("a.wd5.myworkdayjobs.com", t(6, 0.1)), "__cf_bm=x1; _cfuvid=u1; c=1")
        self.assertEqual(jar.header("a.wd5.myworkdayjobs.com", t(6, 0.2)), "__cf_bm=x1; _cfuvid=u1")

    def test_the_real_client_keeps_every_set_cookie_line(self):
        from email.message import Message
        msg = Message()
        msg["Set-Cookie"] = "__cf_bm=x; Expires=Wed, 06 Jan 2027 00:30:00 GMT"
        msg["Set-Cookie"] = "_cfuvid=y; Path=/"
        msg["cf-ray"] = "abc-EWR"
        resp = type("R", (), {"headers": msg})()
        headers = UrllibClient._headers(resp)
        self.assertEqual(headers["set-cookie"].split("\n"),
                         ["__cf_bm=x; Expires=Wed, 06 Jan 2027 00:30:00 GMT", "_cfuvid=y; Path=/"])
        self.assertEqual(headers["cf-ray"], "abc-EWR")


class LogTests(unittest.TestCase):
    def test_only_workday_requests_are_kept_and_flush_writes_them(self):
        conn = fresh_store()
        self.addCleanup(conn.close)
        log = WorkdayLog()
        log.note("https://boards-api.greenhouse.io/v1/boards/a/jobs", "GET", at=JAN6, who="crawler", status=200)
        log.note("https://a.wd3.myworkdayjobs.com/wday/cxs/a/S/jobs", "POST", at=JAN6, who="crawler", status=429,
                 headers={"cf-ray": "r1", "cf-mitigated": "challenge"})
        log.note("https://a.wd3.myworkdayjobs.com/S/siteMap.xml", "GET", at=JAN6, who="workday_sitemap",
                 error="timeout: x")
        self.assertEqual(flush(conn, log, JAN6), 2)
        rows = [tuple(r) for r in conn.execute("SELECT dc, kind, status, cf_ray, cf_mitigated, who, error "
                                               "FROM workday_request ORDER BY request_id")]
        self.assertEqual(rows, [("wd3", "list", 429, "r1", "challenge", "crawler", ""),
                                ("wd3", "sitemap", None, "", "", "workday_sitemap", "timeout: x")])
        self.assertEqual(kind_of("https://a.wd3.myworkdayjobs.com/wday/cxs/a/S/job/US/X_1", "GET"), "detail")

    def test_a_command_with_its_own_polite_client_writes_its_workday_requests(self):
        # The judge, the ATS seed and `crawl probe` build their own PoliteClient: `flush_client` writes what it sent.
        from outreach.judge.config import load_judge_config
        from outreach.judge.fetch import SiteReader
        from tests.fakes import FakeClient, json_response
        conn = fresh_store()
        self.addCleanup(conn.close)
        url = "https://globex.wd12.myworkdayjobs.com/wday/cxs/globex/External/jobs"
        cfg = load_crawl_config()
        polite = PoliteClient(FakeClient({("POST", url): json_response({"total": 0, "jobPostings": []})}), cfg,
                              clock=lambda: 0.0, sleep=lambda s: None, wall=lambda: datetime(2027, 1, 7, tzinfo=UTC))
        polite.post(url, b"{}")
        reader = SiteReader(polite, cfg=load_judge_config(), user_agent=cfg.user_agent, max_redirects=0)
        self.assertEqual(flush_client(conn, getattr(reader, "client", None)), 1)
        self.assertEqual([tuple(r) for r in conn.execute("SELECT dc, kind, who, status FROM workday_request")],
                         [("wd12", "list", "crawler", 200)])
        self.assertEqual(flush_client(conn, polite), 0)  # written once
        self.assertEqual(flush_client(conn, FakeClient({})), 0)  # a client that keeps no notes writes nothing


class PartialTests(unittest.TestCase):
    def test_round_caps_and_short_counts_are_partial(self):
        self.assertTrue(partial_sitemap(100, None))
        self.assertTrue(partial_sitemap(500, None))
        self.assertFalse(partial_sitemap(140, None))
        self.assertTrue(partial_sitemap(140, 965))
        self.assertFalse(partial_sitemap(50, 50))


class DryRunTests(SweepCase):
    def test_jan_6_to_8_lists_what_would_be_sent_and_sends_nothing(self):
        self.board(NV, "NVIDIA", fitting=4)
        self.board(CISCO, "Cisco", fitting=1)
        self.board("aspen.wd5/External", "AspenTech", fitting=0)
        lines = dry_run(self.conn, self.cfg, JAN6, 3)
        self.assertEqual(self.web.sent, [])
        robots = [line for line in lines if line.endswith("/robots.txt")]
        self.assertEqual(len(robots), 6)  # two data centers, three days
        self.assertTrue(lines[0].startswith(f"{JAN6} GET https://nvidia.wd5.myworkdayjobs.com/robots.txt"))
        opened = [line for line in lines if "siteMap.xml" in line]
        self.assertEqual(len(opened), 1)  # Jan 8, after the third good day: AspenTech's turn (NVIDIA read at 01:00)
        self.assertTrue(opened[0].startswith(t(8, 1 + 1 / 3)))
        self.assertEqual(load_gates(self.conn), {})  # the store itself is untouched


if __name__ == "__main__":
    unittest.main()
