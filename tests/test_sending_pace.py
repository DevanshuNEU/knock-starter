"""Company size pacing (#229, #9 2026-11-12): a company's daily first emails and its gap follow its size band.

Shipped bands: up to 100 people 2 a day (gap 60 + 0..60), 101 to 200 4 (60 + 0..30), 201 to 500 5 (45 + 0..30),
501 to 1,000 8 (30 + 0..20), over 1,000 30 (10 + 0..5). No size on file but the job list's big guess (a Workday or
Oracle board, or over 50 open US postings): as 501 to 1,000. No size and no sign of being big: the default, 2.
"""
import dataclasses
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from outreach.sending import accounts as _accounts
from outreach.sending import human, pace, queue, ramp
from outreach.sending.config import load_config
from outreach.sending.simulate import Event, Scenario, cal_days, ny as sim_ny, simulate
from outreach.sending.accounts import in_play as _in_play
from tests import SHIPPED_SEND_CONFIG
from tests.ranking_store import board, decision, evidence, posting
from tests.sendtest import put_day, seed_email_person, seed_message, seed_sent, with_ramp, solo
from tests.storetest import fresh_store, seed_company
from tests.test_sending_config import config_with
from tests.test_sending_queue import MON, ny

SHIPPED = load_config(SHIPPED_SEND_CONFIG)
# The shipped bands with exact gaps (no jitter), on the tests' floor of 1, so a test can count minutes.
CFG = dataclasses.replace(with_ramp(solo(load_config()), ramp_floor=1),
                          size_band_gap_jitter_minutes=(0,) * len(SHIPPED.size_band_daily))


class ShippedBandsTest(unittest.TestCase):
    def test_the_shipped_bands(self):
        self.assertEqual(SHIPPED.size_band_up_to, (100, 200, 500, 1000))
        self.assertEqual(SHIPPED.size_band_daily, (2, 4, 5, 8, 30))
        self.assertEqual(SHIPPED.size_band_gap_minutes, (60, 60, 45, 30, 10))
        self.assertEqual(SHIPPED.size_band_gap_jitter_minutes, (60, 30, 30, 20, 5))
        self.assertEqual(SHIPPED.size_guessed_big_band, 4)
        self.assertEqual((SHIPPED.per_company_daily, SHIPPED.per_company_gap_minutes,
                          SHIPPED.per_company_gap_jitter_minutes), (2, 60, 60))

    def test_a_size_picks_its_band(self):
        got = {size: pace.pace_for(size, False, SHIPPED).daily for size in (1, 100, 101, 200, 201, 500, 501, 1000,
                                                                            1001, 250000)}
        self.assertEqual(got, {1: 2, 100: 2, 101: 4, 200: 4, 201: 5, 500: 5, 501: 8, 1000: 8, 1001: 30, 250000: 30})

    def test_no_size_is_the_default_unless_the_company_looks_big(self):
        self.assertEqual(pace.pace_for(None, False, SHIPPED), pace.CompanyPace(2, 60, 60))
        self.assertEqual(pace.pace_for(None, True, SHIPPED), pace.CompanyPace(8, 30, 20))
        self.assertEqual(pace.pace_for(50, True, SHIPPED).daily, 2)  # a size on file wins over the guess


class BandConfigTest(unittest.TestCase):
    def refused(self, key, **changes):
        with self.assertRaises(ValueError) as cm:
            load_config(config_with(**changes))
        self.assertIn(key, str(cm.exception))

    def test_columns_must_line_up(self):
        self.refused("size_band_daily", size_band_daily="[2, 4, 5, 8]")
        self.refused("size_band_gap_minutes", size_band_gap_minutes="[60, 60]")
        self.refused("size_band_gap_jitter_minutes", size_band_gap_jitter_minutes="[60]")

    def test_bounds_must_increase(self):
        self.refused("size_band_up_to", size_band_up_to="[100, 100, 500, 1000]")
        self.refused("size_band_up_to", size_band_up_to="[0, 200, 500, 1000]")

    def test_a_daily_number_is_at_least_one_and_a_gap_zero_or_more(self):
        self.refused("size_band_daily", size_band_daily="[2, 4, 0, 8, 15]")
        self.refused("size_band_gap_minutes", size_band_gap_minutes="[60, 60, -1, 30, 20]")

    def test_the_guessed_band_must_exist(self):
        self.refused("size_guessed_big_band", size_guessed_big_band="6")
        self.refused("size_guessed_big_band", size_guessed_big_band="0")


class CompanyPacesTest(unittest.TestCase):
    def setUp(self):
        self.db = fresh_store()
        self.addCleanup(self.db.close)

    def paces(self, *ids):
        return pace.company_paces(self.db, set(ids), SHIPPED)

    def test_a_size_fact_sets_the_band(self):
        small, big = seed_company(self.db, "Small"), seed_company(self.db, "Big")
        evidence(self.db, small, "size", num_low=11, num_high=50)
        evidence(self.db, big, "size", num_low=5001, num_high=10000)
        got = self.paces(small, big)
        self.assertEqual((got[small].daily, got[big].daily), (2, 30))

    def test_a_size_on_a_company_merged_into_it_counts(self):
        survivor, dupe = seed_company(self.db, "Ember"), seed_company(self.db, "Ember Inc")
        self.db.execute("UPDATE company SET status = 'removed', remove_reason = 'merged', merged_into = ? "
                        "WHERE company_id = ?", (survivor, dupe))
        evidence(self.db, dupe, "size", num_low=300, num_high=400)
        self.assertEqual(self.paces(survivor)[survivor].daily, 5)

    def test_a_workday_board_makes_a_company_with_no_size_a_guessed_big_one(self):
        cid = seed_company(self.db, "Enterprise")
        board(self.db, cid, ats="workday")
        self.assertEqual(self.paces(cid)[cid].daily, 8)

    def test_an_inactive_enterprise_board_is_no_sign(self):
        cid = seed_company(self.db, "Gone")
        board(self.db, cid, ats="oracle_orc", active=0)
        self.assertEqual(self.paces(cid)[cid].daily, 2)

    def test_the_open_postings_count_starts_from_the_companies_asked_for(self):
        # On the live store a plain JOIN walked the current ruleset's 1.5M decisions for 200 companies (3 s a call).
        from outreach.pipeline import sizes
        ids = [seed_company(self.db, "One"), seed_company(self.db, "Two")]
        plan = [row[3] for row in self.db.execute(
            "EXPLAIN QUERY PLAN " + sizes.US_OPEN_SQL.format(marks="?,?"), ids)]
        searches = [step for step in plan if step.startswith(("SEARCH", "SCAN"))]
        self.assertIn("posting_company_open", searches[0])
        self.assertTrue(searches[0].startswith("SEARCH p "), searches)
        self.assertIn("SEARCH d USING COVERING INDEX decision_us_yes", searches[1])  # never a decision row

    def test_many_open_us_postings_make_a_guessed_big_one(self):
        many, few = seed_company(self.db, "Many"), seed_company(self.db, "Few")
        for _ in range(51):
            decision(self.db, posting(self.db, many), us="yes")
        for _ in range(50):
            decision(self.db, posting(self.db, few), us="yes")
        got = self.paces(many, few)
        self.assertEqual((got[many].daily, got[few].daily), (8, 2))


class QueueUsesTheBandTest(unittest.TestCase):
    def setUp(self):
        self.db = fresh_store()
        self.addCleanup(self.db.close)
        self.n = 0
        put_day(self.db, date(2026, 11, 2), 200)

    def company(self, name, size):
        cid = seed_company(self.db, name)
        evidence(self.db, cid, "size", num_low=size, num_high=size)
        return cid

    def person(self, cid):
        self.n += 1
        return seed_email_person(self.db, cid, f"P{self.n}", f"p{self.n}@acme.co")

    def reason(self, message, now):
        day = ramp.open_day(self.db, _accounts.primary(self.db, CFG), now, CFG)
        return {v.message_id: v for v in queue.verdicts(self.db, now, CFG, _in_play(self.db, CFG), day=day, gate=None)}[message].reason

    def test_a_small_company_stops_at_two_and_a_big_one_goes_on(self):
        small, big = self.company("Tiny", 40), self.company("Giant", 50000)
        for cid, n in ((small, 2), (big, 2)):
            for k in range(n):
                seed_sent(self.db, self.person(cid), at=ny(2, 5 + k))
        small_next = seed_message(self.db, self.person(small))
        big_next = seed_message(self.db, self.person(big))
        self.assertEqual(self.reason(small_next, MON), "per_company_limit")
        self.assertEqual(self.reason(big_next, MON), "ready")

    def test_a_big_company_stops_at_thirty(self):
        big = self.company("Giant", 50000)
        for k in range(29):
            seed_sent(self.db, self.person(big), at=ny(2, 0, 2 * k))
        self.assertEqual(self.reason(seed_message(self.db, self.person(big)), MON), "ready")
        seed_sent(self.db, self.person(big), at=ny(2, 0, 58))
        self.assertEqual(self.reason(seed_message(self.db, self.person(big)), MON), "per_company_limit")

    def test_the_gap_shrinks_with_size(self):
        small, big = self.company("Tiny", 40), self.company("Giant", 50000)
        last = MON - timedelta(minutes=16)
        seed_sent(self.db, self.person(small), at=last)
        seed_sent(self.db, self.person(big), at=last)
        self.assertEqual(self.reason(seed_message(self.db, self.person(small)), MON), "per_company_gap")
        self.assertEqual(self.reason(seed_message(self.db, self.person(big)), MON), "ready")

    def test_the_gap_for_a_band_has_its_own_jitter_and_floor(self):
        big = pace.pace_for(50000, False, SHIPPED)
        last = MON
        gap = human.company_gap(7, last, SHIPPED, big)
        self.assertGreaterEqual(gap, timedelta(minutes=10))
        self.assertLess(gap, timedelta(minutes=15))
        self.assertEqual(human.max_company_gap(SHIPPED), timedelta(minutes=120))


_WORDS = [f"w{n}" for n in range(4000)]


def _distinct_first_email(rng: random.Random, name: str, company: str, index: int) -> tuple[str, str]:
    """A first email whose words are drawn fresh for each person, so 30 colleagues never read as near-identical
    (the simulator's own pools separate only 4)."""
    words = " ".join(rng.sample(_WORDS, 60))
    return (f"Note {index} for {company}",
            f"Hi {name.split()[0]},\n\n{words}\n\nhttps://www.robin-example.com\nhttps://example.com/{index}\n\n"
            "Thanks,\nRobin")


class BigCompanyDayTest(unittest.TestCase):
    def test_a_big_company_gets_its_thirty_first_emails_in_one_day(self):
        """One 20,000-person company with 40 approved, on one Monday, at the shipped pacing (#9, 2026-12-27: the gap is
        10 to 15 minutes, so 30 fit in the 7 hours). The accounts start at 150 a day, or their own first-day limit of
        15 would end the day before the company's does."""
        roomy = tuple(dataclasses.replace(a, ramp_start=150, ramp_ceiling=150) for a in SHIPPED.accounts)
        cfg = dataclasses.replace(SHIPPED, accounts=roomy)
        day = cal_days(date(2026, 11, 16), 1, cfg)[0]
        scenario = Scenario(start=day, days=1, companies=1, people_per_company=40, zones=("America/New_York",),
                            events=(Event(sim_ny(day, "07:00"), "approve", {"count": 40}),),
                            sizes={0: 20000})
        with mock.patch("outreach.sending.simulate._first_email", _distinct_first_email):
            result = simulate(scenario, seed=5, cfg=cfg)
        self.addCleanup(result.close)
        firsts = [s for s in result.sends if s.seq == 0]
        self.assertEqual(len(firsts), 30)
        self.assertGreaterEqual(min(b.at - a.at for a, b in zip(firsts, firsts[1:])), timedelta(minutes=10))


if __name__ == "__main__":
    unittest.main()
