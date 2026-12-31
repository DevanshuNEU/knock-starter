"""One re-check after a reader change (2026-12-22)."""
import unittest

from outreach.crawl.ats import supported_ats
from outreach.crawl.daily.config import READER_OF
from outreach.crawl.recheck import READER_CHANGED, awaiting_recheck
from outreach.store.timefmt import iso_utc


class AwaitingRecheck(unittest.TestCase):
    def test_an_error_older_than_its_readers_change_awaits_a_re_check(self):
        changed = {"teamtailor": "2026-12-21T17:28:00Z"}
        self.assertTrue(awaiting_recheck("teamtailor", "error", "2026-12-21T07:56:22Z", changed))
        self.assertFalse(awaiting_recheck("teamtailor", "error", "2026-12-22T12:19:46Z", changed))  # read since
        self.assertFalse(awaiting_recheck("teamtailor", "ok", "2026-12-21T07:56:22Z", changed))
        self.assertFalse(awaiting_recheck("teamtailor", "error", None, changed))
        self.assertFalse(awaiting_recheck("lever", "error", "2026-12-21T07:56:22Z", changed))

    def test_the_table_names_readers_by_their_canonical_times(self):
        for ats, at in READER_CHANGED.items():
            with self.subTest(ats=ats):
                self.assertIn(ats, supported_ats() | (set(READER_OF) - {"workday"}))
                self.assertEqual(iso_utc(at), at)

    def test_the_readers_changed_for_the_boards_of_dec_21(self):
        # The seven Teamtailor custom domains, NetApp's Eightfold board and the Oracle count drift boards.
        self.assertTrue(awaiting_recheck("teamtailor", "error", "2026-12-21T07:56:22Z"))
        self.assertTrue(awaiting_recheck("eightfold", "error", "2026-12-21T07:48:07Z"))
        self.assertTrue(awaiting_recheck("oracle_orc", "error", "2026-12-21T08:08:10Z"))
        self.assertNotIn("workday", READER_CHANGED)
        self.assertNotIn("icims", READER_CHANGED)


if __name__ == "__main__":
    unittest.main()
