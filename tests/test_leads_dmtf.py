"""DMtheFounder's sample as a source of founder posts (#341)."""
import io
import json
import unittest
from pathlib import Path
from unittest import mock

from outreach.leads import __main__ as cli
from outreach.leads.dmtf import DmtfError, poll
from outreach.leads.rules import load_leads_config
from tests.fakes import FakeClient, json_response, status_response, text_response
from tests.storetest import fresh_store

T = "2026-11-30T15:00:00Z"
SAMPLE = json.loads((Path(__file__).parent / "fixtures/leads/dmtf_sample.json").read_text(encoding="utf-8"))
URL = load_leads_config().sample_url


class DmtfPollTest(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_store()
        self.addCleanup(self.conn.close)

    def run_poll(self, reply):
        return poll(self.conn, FakeClient({URL: reply}), T, load_leads_config())

    def test_adds_then_nothing(self):
        first = self.run_poll(json_response(SAMPLE))
        self.assertEqual((first.read, first.added), (10, 10))
        second = self.run_poll(json_response(SAMPLE))
        self.assertEqual((second.read, second.added, second.fit), (10, 0, 0))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM lead_post").fetchone()[0], 10)

    def test_verdicts_on_the_real_sample(self):
        self.run_poll(json_response(SAMPLE))
        rows = {r["title"]: (r["verdict"], r["why"]) for r in self.conn.execute("SELECT title, verdict, why FROM lead_post")}
        self.assertEqual(rows["Post-training / ML Infra Engineer at Latent"], ("other", "Not one of your roles (ml)."))
        self.assertEqual(rows["Engineers at Weave"], ("fit", "Engineering role."))
        self.assertEqual(rows["Founding Engineer at Stealth Startup (ex-Ramp founders)"][0], "fit")
        self.assertEqual(rows["Backend Software Engineer (Go) at Phielia"][0], "fit")
        self.assertEqual(rows["Frontend Engineer at Circo"][0], "other")
        self.assertEqual(rows["Marketing Lead at Metriqual"], ("other", "Not an engineering role."))
        fit = {t for t, (v, _) in rows.items() if v == "fit"}
        self.assertEqual(len(fit), 3, fit)

    def test_row_fields(self):
        self.run_poll(json_response(SAMPLE))
        row = self.conn.execute("SELECT * FROM lead_post WHERE title = 'Engineers at Weave'").fetchone()
        self.assertEqual(row["source"], "dmtf")
        self.assertTrue(row["url"].startswith("https://dmthefounder.com/jobs/"))
        self.assertIsNone(row["post_url"])
        self.assertEqual(row["company_name"], "Weave")
        self.assertEqual(row["location"], "San Francisco, CA")
        self.assertTrue(row["author_handle"])
        self.assertRegex(row["posted_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_http_error_raises(self):
        with self.assertRaises(DmtfError):
            self.run_poll(status_response(500))

    def test_bad_body_raises(self):
        with self.assertRaises(DmtfError):
            self.run_poll(json_response({"x": 1}))
        with self.assertRaises(DmtfError):
            self.run_poll(text_response("<html>"))

    def test_row_without_id_is_counted_not_stored(self):
        report = self.run_poll(json_response({"data": [{"title": "No id"}, SAMPLE["data"][0]]}))
        self.assertEqual((report.read, report.added, report.skipped), (1, 1, 1))


class CliTest(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_store()
        self.addCleanup(self.conn.close)

    def test_refuses_outside_the_live_checkout(self):
        out = io.StringIO()
        with mock.patch("outreach.leads.__main__.live_checkout.is_live", return_value=False):
            self.assertEqual(cli.main(["poll"], stdout=out), 2)
        self.assertIn("only in the live checkout", out.getvalue())

    def test_records_a_good_poll(self):
        out = io.StringIO()
        self.assertEqual(cli.main(["poll"], stdout=out, client=FakeClient({URL: json_response(SAMPLE)}),
                                  conn=self.conn), 0)
        self.assertEqual(out.getvalue().strip(), "leads: read 10, added 10 (3 fit)")
        row = self.conn.execute("SELECT ok, line FROM lead_poll WHERE source = 'dmtf'").fetchone()
        self.assertEqual((row["ok"], row["line"]), (1, "leads: read 10, added 10 (3 fit)"))

    def test_records_a_failed_poll(self):
        out = io.StringIO()
        self.assertEqual(cli.main(["poll"], stdout=out, client=FakeClient({URL: status_response(503)}),
                                  conn=self.conn), 1)
        row = self.conn.execute("SELECT ok, line FROM lead_poll WHERE source = 'dmtf'").fetchone()
        self.assertEqual(row["ok"], 0)
        self.assertIn("HTTP 503", row["line"])


if __name__ == "__main__":
    unittest.main()
