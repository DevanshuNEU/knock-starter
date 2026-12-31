"""Big companies seen (2026-12-21): a posting that states no level at a large company is at his level, a company of 10
or fewer people is set aside, and no filter drops a posting without saying why.

Made-up companies on a fresh store; nothing here reaches the network or the live store.
"""
import unittest

from outreach.pipeline.joblist import ASIDE, JobFilters, query
from outreach.store.timefmt import utcnow
from tests.test_pipeline_joblist import NOW, JobListCase


def listed(conn, cid, *, low=1000, system="Workday wd1", url="https://example-big.wd1.myworkdayjobs.com/External"):
    now = utcnow()
    conn.execute("INSERT INTO big_employer(company_id, headcount_low, careers_system, careers_url, added_at, updated_at) "
                 "VALUES (?, ?, ?, ?, ?, ?)", (cid, low, system, url, now, now))


class LargeCompanyLevelNotStatedTests(JobListCase):
    def not_stated(self, company, title="Software Engineer", us="yes"):
        return self.job(company, title, tier="not_stated", ok=0, level_state="uncertain", us=us)

    def row(self, pid, view):
        return next(r for r in self.run_query(view=view).rows if r.posting_id == pid)

    def test_over_a_thousand_people_a_us_posting_with_no_stated_level_is_at_your_level(self):
        pid = self.not_stated(self.company("Bigco Systems", size=5000))
        self.assertEqual(self.ids(), [pid])
        self.assertIsNone(self.row(pid, "your_level").aside)

    def test_on_the_big_employer_list_it_counts_even_under_a_thousand_people(self):
        co = self.company("Listed Midco", size=900)
        listed(self.conn, co, low=300)
        pid = self.not_stated(co)
        self.assertEqual((self.ids(), self.ids(view="higher")), ([pid], []))

    def test_a_merged_away_company_on_the_list_counts_for_its_survivor(self):
        survivor, dupe = self.company("Merged Bigco", size=900), self.company("Merged Bigco Inc")
        listed(self.conn, dupe, low=10000)
        self.conn.execute("UPDATE company SET merged_into = ?, status = 'removed', remove_reason = 'merged' "
                          "WHERE company_id = ?", (survivor, dupe))
        pid = self.not_stated(survivor)
        self.assertEqual(self.ids(), [pid])

    def test_a_senior_title_stays_higher_and_says_why(self):
        co = self.company("Bigco Cloud", size=20000)
        senior = [self.not_stated(co, t) for t in ("Senior Software Engineer", "Staff Engineer, Payments",
                                                   "Sr. Backend Engineer", "Engineering Manager", "Tech Lead, Search")]
        plain = self.not_stated(co, "Software Engineer, Payments")
        self.assertEqual(self.ids(), [plain])
        self.assertEqual(sorted(self.ids(view="higher")), sorted(senior))
        self.assertEqual({self.row(p, "higher").aside for p in senior}, {ASIDE["senior_title"]})

    def test_a_company_of_three_hundred_to_a_thousand_not_on_the_list_stays_higher_with_its_reason(self):
        pid = self.not_stated(self.company("Midco", size=900))
        self.assertEqual((self.ids(), self.ids(view="higher")), ([], [pid]))
        self.assertEqual(self.row(pid, "higher").aside, ASIDE["big_not_stated"])

    def test_a_posting_not_read_as_us_stays_higher_with_its_reason(self):
        pid = self.not_stated(self.company("Bigco Global", size=5000), us="unknown")
        self.assertEqual(self.ids(), [])
        self.assertEqual(self.row(pid, "higher").aside, ASIDE["us_unconfirmed"])

    def test_a_level_above_his_says_so(self):
        pid = self.job(self.company("Bigco Labs", size=5000), tier="swe2", ok=0, level_state="reject", us="yes")
        self.assertEqual(self.row(pid, "higher").aside, ASIDE["above"])

    def test_a_giants_list_name_counts_as_large(self):
        pid = self.not_stated(self.company("Twitch"))  # a giants list name with no size on file
        self.assertEqual(self.ids(), [pid])


class TinyCompanyTests(JobListCase):
    def test_ten_or_fewer_people_is_set_aside_with_the_reason(self):
        tiny, eleven, unknown = self.company("Tinyco", size=10), self.company("Elevenco", size=11), self.company()
        a, b, c = self.job(tiny), self.job(eleven), self.job(unknown)
        page = self.run_query()
        self.assertEqual(sorted(r.posting_id for r in page.rows), sorted([b, c]))
        self.assertEqual(page.counts["set_aside"], 1)
        aside = self.run_query(view="set_aside")
        self.assertEqual([(r.posting_id, r.aside) for r in aside.rows], [(a, ASIDE["tiny"])])

    def test_a_tiny_company_posting_above_his_level_stays_higher(self):
        pid = self.job(self.company("Tinyco Two", size=4), tier="swe2", ok=0, level_state="reject")
        self.assertEqual((self.ids(view="set_aside"), self.ids(view="higher")), ([], [pid]))

    def test_size_low_alone_of_ten_or_fewer_counts(self):
        pid = self.job(self.company("Tinyco Three", size_low=3))
        self.assertEqual((self.ids(), self.ids(view="set_aside")), ([], [pid]))


class NothingDroppedTests(JobListCase):
    def test_every_listed_posting_is_in_one_tab_and_every_tab_but_yours_says_why(self):
        big, mid, tiny, small = (self.company(n, size=s) for n, s in
                                 (("Bigco", 5000), ("Midco", 900), ("Tinyco", 2), ("Smallco", 40)))
        pids = [
            self.job(big, tier="not_stated", ok=0, level_state="uncertain", us="yes"),
            self.job(big, "Principal Engineer", tier="not_stated", ok=0, level_state="uncertain", us="yes"),
            self.job(big, tier="not_stated", ok=0, level_state="uncertain", us="unknown"),
            self.job(mid, tier="not_stated", ok=0, level_state="uncertain", us="yes"),
            self.job(tiny),
            self.job(small),
            self.job(small, tier="swe2", ok=0, level_state="reject"),
            self.job(small, "Data Analyst", role="other"),
        ]
        seen = {}
        for view in ("your_level", "higher", "other", "set_aside"):
            page = query(self.conn, NOW, JobFilters(view=view), None, 50)
            self.assertEqual(page.total, len(page.rows))
            for r in page.rows:
                self.assertNotIn(r.posting_id, seen)
                seen[r.posting_id] = view
                if view in ("higher", "set_aside"):
                    self.assertIn(r.aside, ASIDE.values())
                else:
                    self.assertIsNone(r.aside)
        self.assertEqual(sorted(seen), sorted(pids))
        self.assertEqual(sum(page.counts.values()), len(pids))


if __name__ == "__main__":
    unittest.main()
