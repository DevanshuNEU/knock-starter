"""A quiet period (`[quiet_until]`, 2026-12-22): nothing is sent to a host until its time, from any path."""
import dataclasses
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from outreach.crawl.config import CONFIG_PATH, load_crawl_config
from outreach.crawl.polite import HostGated, HostQuiet, HostTripped, PoliteClient
from tests.fakes import FakeClient, json_response
from tests.test_crawl_daily import DailyCase
from tests.test_crawl_tick import T0, TickCase

UTC = timezone.utc
WD5 = "https://nvidia.wd5.myworkdayjobs.com/wday/cxs/nvidia/NVIDIAExternalCareerSite/jobs"
WD12 = "https://globex.wd12.myworkdayjobs.com/wday/cxs/globex/External/jobs"
GH = "https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true"


class ShippedQuietTests(unittest.TestCase):
    def test_every_workday_data_center_is_quiet_for_14_days_from_dec_22(self):
        cfg = load_crawl_config()
        until = cfg.quiet_until["myworkdayjobs.com"]
        self.assertGreaterEqual(until, datetime(2027, 1, 5, tzinfo=UTC))
        day = datetime(2026, 12, 23, tzinfo=UTC)
        for host in ("nvidia.wd5.myworkdayjobs.com", "hpe.wd5.myworkdayjobs.com", "x.wd1.myworkdayjobs.com",
                     "y.wd3.myworkdayjobs.com", "nc.wd108.myworkdayjobs.com", "wd12.myworkdayjobs.com",
                     "myworkdayjobs.com"):
            self.assertIsNotNone(cfg.quiet_host(host, day), host)
        self.assertIsNone(cfg.quiet_host("boards-api.greenhouse.io", day))
        self.assertIsNone(cfg.quiet_host("notmyworkdayjobs.com", day))
        self.assertIsNone(cfg.quiet_host("nvidia.wd5.myworkdayjobs.com", until))  # its time has come
        self.assertTrue(cfg.reads("workday"))  # quiet, not switched off: discovery and board state stay as they are


class LoadTests(unittest.TestCase):
    def load(self, table: str):
        text = CONFIG_PATH.read_text(encoding="utf-8")
        head, _, rest = text.partition("[quiet_until]")
        rest = rest[rest.index("\n[") + 1:]  # drop the shipped table
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.toml"
            p.write_text(head + table + "\n" + rest, encoding="utf-8")
            return load_crawl_config(p)

    def test_a_time_with_its_offset_loads(self):
        cfg = self.load('[quiet_until]\n"Example.COM" = 2027-01-06T00:00:00Z\n')
        self.assertEqual(cfg.quiet_until, {"example.com": datetime(2027, 1, 6, tzinfo=UTC)})

    def test_a_time_without_an_offset_or_a_bare_date_is_refused(self):
        for value in ("2027-01-06T00:00:00", "2027-01-06", '"2027-01-06"'):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "quiet_until.example.com"):
                self.load(f'[quiet_until]\n"example.com" = {value}\n')

    def test_no_table_means_no_quiet_host(self):
        cfg = self.load("")
        self.assertEqual(cfg.quiet_until, {})


class PoliteQuietTests(unittest.TestCase):
    def client(self, now):
        cfg = dataclasses.replace(load_crawl_config(), quiet_until={"myworkdayjobs.com": datetime(2027, 1, 6, tzinfo=UTC)})
        inner = FakeClient({("POST", WD5): json_response({"total": 0, "jobPostings": []}),
                            ("POST", WD12): json_response({"total": 0, "jobPostings": []}), GH: json_response({})})
        return PoliteClient(inner, cfg, clock=lambda: 0.0, sleep=lambda s: None, wall=lambda: now), inner

    def test_a_quiet_host_gets_nothing_and_counts_as_an_open_breaker(self):
        polite, inner = self.client(datetime(2026, 12, 22, 20, tzinfo=UTC))
        with self.assertRaises(HostQuiet) as e:
            polite.post(WD5, b"{}")
        self.assertIsInstance(e.exception, HostTripped)
        self.assertEqual(inner.requests, [])
        polite.get(GH)  # another host is not touched
        self.assertEqual(len(inner.requests), 1)
        self.assertEqual(polite.trips(), {})  # nothing tripped: no pause is stored for it

    def test_after_its_time_the_host_is_asked_again(self):
        polite, inner = self.client(datetime(2027, 1, 6, tzinfo=UTC))
        polite.post(WD12, b"{}")
        self.assertEqual(len(inner.requests), 1)
        # wd5 refused Knock before the quiet period, so after it only the canary and the sweep may read it.
        with self.assertRaises(HostGated):
            polite.post(WD5, b"{}")
        self.assertEqual(len(inner.requests), 1)


class TickQuietTests(TickCase):
    def test_a_due_workday_board_is_not_read_and_keeps_its_state(self):
        bid = self.board("nvidia.wd5/NVIDIAExternalCareerSite", ats="workday")
        self.read_before(bid, 3 * 86400, result="ok")
        before = dict(self.row(bid))
        cfg = dataclasses.replace(self.cfg, quiet_until={"myworkdayjobs.com": datetime(2026, 10, 23, tzinfo=UTC)})
        self.tick({}, cfg=cfg)  # no route: any request would be unrouted and fail the helper
        after = dict(self.row(bid))
        for key in ("last_read", "last_read_at", "error_streak", "empty_streak", "last_error", "last_good_read_at"):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual([r for r in self.reads(bid) if r["result"] == "error"], [])

    def test_the_run_judges_the_quiet_time_by_its_own_clock(self):
        # Quiet until Nov 1, 2026: over by the wall clock, still on at the run's time (Oct 22). Read by the run's
        # time, nothing is sent; read by the wall clock, the Workday request would go out unrouted and fail the helper.
        self.board("nvidia.wd5/NVIDIAExternalCareerSite", ats="workday")
        cfg = dataclasses.replace(self.cfg, quiet_until={"myworkdayjobs.com": datetime(2026, 11, 1, tzinfo=UTC)})
        self.assertLess(datetime.fromisoformat(T0.replace("Z", "+00:00")), cfg.quiet_until["myworkdayjobs.com"])
        self.tick({}, cfg=cfg)
        self.assertEqual(self.client.requests, [])



class DailyQuietTests(DailyCase):
    def test_a_daily_reader_sends_nothing_to_a_quiet_host_and_the_board_waits(self):
        self.cfg = dataclasses.replace(self.cfg, quiet_until={"initech.example": datetime(2027, 1, 6, tzinfo=UTC)})
        report, client = self.run_pass({})  # no route: any request would be unrouted and fail the helper
        self.assertEqual(client.requests, [])
        self.assertEqual((report.reads, report.errors, report.waiting), (0, 0, 1))
        self.assertIsNone(self.source())  # nothing written: not a failure, not a stop

    def test_after_its_time_the_daily_reader_reads_again(self):
        self.cfg = dataclasses.replace(self.cfg, quiet_until={"initech.example": datetime(2026, 11, 1, tzinfo=UTC)})
        report, _ = self.run_pass(self.site(["E1"], {"E1": "2026-11-28"}))
        self.assertEqual((report.reads, report.ok), (1, 1))


if __name__ == "__main__":
    unittest.main()
