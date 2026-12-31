"""The daily test that turns iCIMS back on by itself (his ask, Dec 26): one plain request each to AMD's and Garmin's job
lists from the day iCIMS named, both good turns the reader on slowly, anything else tries again the next day."""
import dataclasses
import json
import unittest
from unittest import mock

from outreach.crawl import comeback
from outreach.crawl.ats.icims import list_url
from outreach.crawl.cadence import add_seconds
from outreach.crawl.comeback import (
    SPREAD_S, Comeback, comeback_views, live_config, load_comebacks, next_try, run_comebacks)
from outreach.crawl.config import CONFIG_PATH, load_crawl_config
from outreach.net import FetchError
from tests.fakes import FakeClient, json_response, status_response, text_response
from tests.storetest import fresh_store, seed_board, seed_company
from tests.test_crawl_tick import TickCase, gh, ok

FIXTURE = CONFIG_PATH.parents[2] / "tests" / "fixtures" / "crawl" / "icims_jibe_jobs.json"
JOBS = json.loads(FIXTURE.read_text(encoding="utf-8"))
AMD, GARMIN = "careers.amd.com", "careers.garmin.com"
BACK = "2026-12-29T05:00:00Z"  # midnight in Boston
DUE = "2026-12-29T05:10:00Z"
NEXT = "2026-12-30T05:00:00Z"
DOWN = FetchError("timeout", "https://x")


def good():
    return json_response(JOBS)


def routes(amd, garmin):
    return {list_url(AMD, 1): amd, list_url(GARMIN, 1): garmin}


class Case(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_store()
        self.addCleanup(self.conn.close)
        self.cfg = load_crawl_config()
        self.boards = {t: seed_board(self.conn, seed_company(self.conn, name), "icims", t)
                       for name, t in (("Acme", "jobs.acme.com"), ("Garmin", GARMIN), ("AMD", AMD),
                                       ("Plain", "careers-plain.icims.com"))}
        self.conn.execute("UPDATE board SET next_read_at = '2026-12-22T00:00:00Z'")

    def run_at(self, now, amd=None, garmin=None):
        self.client = FakeClient(routes(amd or good(), garmin or good()))
        return run_comebacks(self.conn, self.client, cfg=live_config(self.conn, self.cfg), now=now)

    def view(self, now):
        got, = comeback_views(self.conn, now, self.cfg)
        return got

    def due(self, token):
        return self.conn.execute("SELECT next_read_at FROM board WHERE board_id = ?", (self.boards[token],)).fetchone()[0]


class TheTest(Case):
    def test_nothing_is_sent_before_its_day(self):
        self.assertEqual(self.run_at("2026-12-29T04:59:59Z"), {})
        self.assertEqual(self.client.requests, [])
        self.assertEqual(load_comebacks(self.conn), {})

    def test_two_good_lists_turn_it_on_with_one_request_each(self):
        self.assertEqual(self.run_at(DUE), {"icims": {"passed": True, "failed": {}}})
        self.assertEqual(self.client.requests, [list_url(AMD, 1), list_url(GARMIN, 1)])
        self.assertFalse(self.cfg.reads("icims"))
        on = live_config(self.conn, self.cfg)
        self.assertTrue(on.reads("icims"))
        self.assertEqual(sorted(on.ats_off), ["pinpoint", "smartrecruiters"])  # robots.txt says no: they stay off
        self.assertEqual(self.run_at("2026-12-30T05:10:00Z"), {})  # it never asks again
        self.assertEqual(self.client.requests, [])

    def test_the_boards_come_back_over_a_day_the_tested_ones_first(self):
        self.run_at(DUE)
        self.assertEqual([self.due(t) for t in (GARMIN, AMD, "jobs.acme.com")],
                         [DUE, add_seconds(DUE, SPREAD_S // 3), add_seconds(DUE, 2 * SPREAD_S // 3)])
        self.assertEqual(self.due("careers-plain.icims.com"), "2026-12-22T00:00:00Z")  # no reader for these

    def test_one_that_gives_no_list_keeps_it_off_until_the_next_day(self):
        for name, bad in (("no answer", DOWN), ("error", status_response(503)), ("a page, not a list", text_response("<html>")),
                          ("an empty list", json_response({"jobs": [], "totalCount": 0}))):
            with self.subTest(name):
                self.conn.execute("DELETE FROM pipeline_meta WHERE key = ?", (comeback.STATE_KEY,))
                got = self.run_at(DUE, amd=bad)["icims"]
                self.assertEqual((got["passed"], list(got["failed"])), (False, [AMD]))
                self.assertEqual(self.client.requests, [list_url(AMD, 1), list_url(GARMIN, 1)])  # one each, no retry
                self.assertFalse(live_config(self.conn, self.cfg).reads("icims"))
                self.assertEqual(self.due(AMD), "2026-12-22T00:00:00Z")
                self.assertEqual(self.run_at("2026-12-30T04:59:00Z"), {})
                self.assertEqual(self.client.requests, [])
        self.assertTrue(self.run_at(NEXT)["icims"]["passed"])

    def test_the_next_try_is_the_next_midnight_even_after_a_late_one(self):
        back = self.cfg.ats_back["icims"]
        for last, now, want in ((None, "2026-12-27T05:00:00Z", BACK), (None, DUE, DUE), (DUE, DUE, NEXT),
                                ("2026-12-30T04:50:00Z", "2026-12-30T04:51:00Z", NEXT),
                                ("2026-12-29T22:00:00Z", "2027-01-02T09:00:00Z", "2027-01-02T09:00:00Z")):
            with self.subTest(last=last, now=now):
                self.assertEqual(next_try(Comeback(last_at=last), back, now), want)
        self.assertIsNone(next_try(Comeback(last_at=DUE, passed_at=DUE), back, NEXT))

    def test_a_run_that_dies_half_way_has_used_the_days_try(self):
        with mock.patch.object(comeback, "adapter_for", side_effect=RuntimeError("killed")), self.assertRaises(RuntimeError):
            self.run_at(DUE)
        self.assertEqual(self.run_at("2026-12-29T05:40:00Z"), {})
        self.assertEqual(self.client.requests, [])
        self.assertEqual(self.view("2026-12-29T05:40:00Z").state, "failed")

    def test_a_state_that_cannot_be_read_leaves_it_off(self):
        for value in ("not json", "[]", '{"icims": {"what": 1}}', '{"icims": 3}'):
            self.conn.execute("INSERT INTO pipeline_meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET "
                              "value = excluded.value", (comeback.STATE_KEY, value))
            with self.subTest(value):
                self.assertFalse(live_config(self.conn, self.cfg).reads("icims"))

    def test_turned_on_by_hand_it_asks_nothing_and_shows_nothing(self):
        self.cfg = dataclasses.replace(self.cfg, ats_off={})
        self.assertEqual(self.run_at(DUE), {})
        self.assertEqual(self.client.requests, [])
        self.assertEqual(comeback_views(self.conn, DUE, self.cfg), [])


class TheView(Case):
    def test_what_today_shows_before_after_a_failure_and_after_a_pass(self):
        got = self.view("2026-12-27T05:00:00Z")
        self.assertEqual((got.state, got.next_at, got.names, got.failed, got.back_by),
                         ("waiting", BACK, ["AMD", "Garmin"], [], None))
        self.run_at(DUE, garmin=DOWN)
        got = self.view(DUE)
        self.assertEqual((got.state, got.next_at, got.last_at, got.failed), ("failed", NEXT, DUE, ["Garmin"]))
        self.run_at(NEXT)
        got = self.view(NEXT)
        self.assertEqual((got.state, got.next_at, got.failed, got.back_by), ("passed", None, [], add_seconds(NEXT, SPREAD_S)))


class TheTick(TickCase):
    """The step inside the crawl tick, with the date moved to the tick tests' own clock (T0)."""
    T0 = "2026-10-22T08:00:00Z"

    def setUp(self):
        super().setUp()
        back = load_crawl_config().ats_back["icims"].replace(month=10, day=22)
        self.cfg = dataclasses.replace(self.cfg, ats_back={"icims": back})
        self.board("acme")
        self.amd = self.board(AMD, ats="icims")

    def test_a_pass_is_reported_and_the_next_tick_reads_the_boards(self):
        report = self.tick({gh("acme"): ok(), **routes(good(), good())})
        self.assertEqual((report.comeback, report.comeback_error), ({"icims": {"passed": True, "failed": {}}}, ""))
        kept = json.loads(self.jobs("read_boards")[-1]["summary"])
        self.assertEqual(kept["comeback"], {"icims": {"passed": True, "failed": {}}})
        self.assertEqual(self.reads(self.amd), [])  # this run was still off
        self.tick({f"https://{AMD}/api/jobs?page={n}&sortBy=posted_date&descending=true&internal=false": good()
                   for n in (1, 2)} | {gh("acme"): ok()}, now_fn=lambda: "2026-10-22T08:30:00Z")
        self.assertEqual(len(self.reads(self.amd)), 1)

    def test_a_tick_that_could_read_nothing_sends_no_test(self):
        report = self.tick({gh("acme"): FetchError("network", "offline")})
        self.assertIsNone(report.comeback)
        self.assertNotIn(list_url(AMD, 1), self.client.requests)
        self.assertEqual(load_comebacks(self.conn), {})

    def test_a_crash_in_the_test_leaves_the_tick_as_it_was(self):
        with mock.patch.object(comeback, "run_comebacks", side_effect=RuntimeError("boom")):
            report = self.tick({gh("acme"): ok()})
        self.assertEqual((report.ok, report.comeback), (1, None))
        self.assertIn("boom", report.comeback_error)


if __name__ == "__main__":
    unittest.main()
