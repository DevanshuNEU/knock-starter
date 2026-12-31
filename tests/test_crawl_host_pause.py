"""#327: a site that tripped the breaker stays paused across runs, for its Retry-After or pause_default_s, at most
pause_max_s, and the run that tripped it records why. Before this, the next crawl (about 5 minutes later) started from
zero and asked again."""
import json

from outreach.crawl import host_pause
from outreach.net import Response
from tests.fakes import FakeClient, status_response
from tests.test_crawl_tick import T0, TickCase, at, gh, ok


def too_many(**headers: str) -> Response:
    return Response(429, "", b"", {k.replace("_", "-"): v for k, v in headers.items()})


class HostPauseTests(TickCase):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.board("a"), self.board("b")

    def stored(self) -> dict:
        row = self.conn.execute("SELECT value FROM pipeline_meta WHERE key = ?", (host_pause.KEY,)).fetchone()
        return json.loads(row[0]) if row else {}

    def test_a_429_with_retry_after_pauses_the_site_for_that_long_and_says_why(self):
        self.tick({gh("a"): too_many(retry_after="1200"), gh("b"): ok()})
        entry = self.stored()["greenhouse.io"]
        self.assertEqual((entry["until"], entry["at"], entry["status"], entry["reason"]),
                         (at(1200), T0, 429, "too_many"))
        self.assertEqual(entry["url"], gh("a"))
        job, = self.jobs("read_boards")
        self.assertEqual(json.loads(job["summary"])["host_pause"]["greenhouse.io"]["until"], at(1200))

    def test_the_next_run_sends_nothing_to_a_paused_site_and_defers_its_boards(self):
        self.tick({gh("a"): too_many(retry_after="1200"), gh("b"): ok()})
        self.conn.execute("UPDATE board SET next_read_at = NULL")  # due again, so only the pause can hold them
        self.tick({gh("a"): ok(), gh("b"): ok()}, now_fn=lambda: at(300))
        self.assertEqual(self.client.requests, [])
        later, = self.jobs("read_boards")[1:]
        summary = json.loads(later["summary"])
        self.assertEqual((summary["read"], summary["deferred"]), (0, 2))
        self.assertNotIn("host_pause", summary)  # nothing new tripped it: the stored pause is kept as it was
        self.assertEqual(self.stored()["greenhouse.io"]["until"], at(1200))

    def test_once_the_pause_has_passed_the_site_is_read_again(self):
        self.tick({gh("a"): too_many(retry_after="1200"), gh("b"): ok()})
        self.conn.execute("UPDATE board SET next_read_at = NULL")
        report = self.tick({gh("a"): ok(), gh("b"): ok()}, now_fn=lambda: at(1201))
        self.assertEqual(report.ok, 2)
        self.assertEqual(self.stored(), {})  # a passed pause is dropped when the store is next written

    def test_no_retry_after_pauses_for_the_default(self):
        self.tick({gh("a"): status_response(429), gh("b"): ok()})
        self.assertEqual(self.stored()["greenhouse.io"]["until"], at(self.cfg.pause_default_s))

    def test_a_huge_retry_after_is_capped(self):
        self.tick({gh("a"): too_many(retry_after="999999"), gh("b"): ok()})
        self.assertEqual(self.stored()["greenhouse.io"]["until"], at(self.cfg.pause_max_s))

    def test_a_tiny_retry_after_still_waits_a_minute(self):
        self.tick({gh("a"): too_many(retry_after="5"), gh("b"): ok()})
        self.assertEqual(self.stored()["greenhouse.io"]["until"], at(60))

    def test_another_site_is_not_held_by_a_paused_one(self):
        self.tick({gh("a"): too_many(retry_after="1200"), gh("b"): ok()})
        lever_board = self.board("acme", ats="lever")
        client = FakeClient({"https://api.lever.co/v0/postings/acme?mode=json": status_response(404),
                             "https://api.eu.lever.co/v0/postings/acme?mode=json": status_response(404)})
        self.conn.execute("UPDATE board SET next_read_at = NULL")
        from outreach.crawl.tick import run_tick
        run_tick(self.conn, client, cfg=self.cfg, now_fn=lambda: at(300), clock=self.clock, sleep=self.clock.sleep)
        self.assertTrue(all("lever.co" in u for u in client.requests), client.requests)
        self.assertTrue(client.requests)
        self.assertEqual(self.row(lever_board)["last_read"], "error")
