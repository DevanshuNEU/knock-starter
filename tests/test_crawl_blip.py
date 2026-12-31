"""A connectivity blip: DNS failures on unrelated sites at once (2026-12-22)."""
import unittest

from outreach.crawl.blip import BLIP_WINDOW_S, blip_members, dns_site, jitter_s
from outreach.crawl.cadence import add_seconds

DNS = "<urlopen error [Errno 8] nodename nor servname provided, or not known>"
T = "2026-12-22T18:26:23Z"


class DnsSite(unittest.TestCase):
    def test_the_errors_the_store_wrote_on_dec_22(self):
        cases = {
            f"fetch failed: network: https://api.lever.co/v0/postings/ajax?mode=json: {DNS}": "lever.co",
            f"fetch failed: network: https://west4thstrategy.applytojob.com/apply/jobs: {DNS}": "applytojob.com",
            f"fetch failed: network: https://exadel.wd503.myworkdayjobs.com/wday/cxs/exadel/Exadel/jobs: {DNS}":
                "myworkdayjobs.com",
            "fetch failed: network: https://x.example.com/jobs: <urlopen error [Errno -2] Name or service not known>":
                "example.com",
        }
        for error, site in cases.items():
            with self.subTest(error=error):
                self.assertEqual(dns_site(error), site)

    def test_anything_else_is_no_dns_failure(self):
        for error in (
            f"fetch failed: network: https://boards-api.eu.greenhouse.io/v1/boards/acme/jobs: {DNS}",  # no record
            "fetch failed: timeout: https://api.lever.co/v0/postings/acme: <urlopen error timed out>",
            "fetch failed: network: https://api.lever.co/v0/postings/acme: <urlopen error [Errno 61] refused>",
            "HTTP 502 from https://api.lever.co/v0/postings/acme",
            "'careers.onpay.com' is not a valid teamtailor token",
            "",
        ):
            with self.subTest(error=error):
                self.assertIsNone(dns_site(error))


class BlipMembers(unittest.TestCase):
    def test_three_sites_within_the_window_are_a_blip(self):
        later = add_seconds(T, BLIP_WINDOW_S)
        got = blip_members([(T, "lever.co"), (T, "greenhouse.io"), (later, "ashbyhq.com"), (T, "lever.co")])
        self.assertEqual(got, {0, 1, 2, 3})

    def test_many_boards_on_two_sites_are_no_blip(self):
        self.assertEqual(blip_members([(T, "lever.co")] * 5 + [(T, "greenhouse.io")] * 5), set())

    def test_failures_far_apart_are_no_blip(self):
        far = add_seconds(T, BLIP_WINDOW_S + 1)
        self.assertEqual(blip_members([(T, "lever.co"), (T, "greenhouse.io"), (far, "ashbyhq.com")]), set())

    def test_only_the_failures_near_the_blip_belong_to_it(self):
        hour = add_seconds(T, 3600)
        got = blip_members([(T, "a.co"), (T, "b.co"), (T, "c.co"), (hour, "d.co")])
        self.assertEqual(got, {0, 1, 2})


class Jitter(unittest.TestCase):
    def test_the_jitter_stays_in_its_span_and_spreads_boards(self):
        spread = {jitter_s(b, T, 1800) for b in range(50)}
        self.assertTrue(all(0 <= j < 1800 for j in spread))
        self.assertGreater(len(spread), 40)
        self.assertEqual(jitter_s(7, T, 1800), jitter_s(7, T, 1800))


if __name__ == "__main__":
    unittest.main()
