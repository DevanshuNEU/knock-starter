"""Migration 0028: the big employer table, and ten boards that stop being read, each with an event that says why."""
import json
import sqlite3
import unittest

from outreach.store.migrate import MIGRATIONS_DIR
from tests.storetest import fresh_store, seed_board, seed_company

SQL = (MIGRATIONS_DIR / "0028_big_employers.sql").read_text()
DETACHED = (("breezy", "pt-git-gow-ayo"), ("smartrecruiters", "meta1"), ("jazzhr", "intuit"),
            ("smartrecruiters", "intuit2"), ("greenhouse", "xai"), ("greenhouse", "abnormalsecurity"),
            ("greenhouse", "shein"), ("ashby", "whatnot"), ("ashby", "confluent"), ("workday", "netflix.wd108/Netflix"))


class BigEmployersMigrationTest(unittest.TestCase):
    def setUp(self):
        self.db = fresh_store()
        self.addCleanup(self.db.close)

    def board(self, ats, token):
        return seed_board(self.db, seed_company(self.db, f"{ats} {token}"), ats=ats, token=token)

    def events(self):
        return self.db.execute("SELECT entity_id, actor, detail FROM event WHERE kind = 'board_detached' "
                               "ORDER BY entity_id").fetchall()

    def test_the_ten_go_inactive_with_a_reason_and_nothing_else_changes(self):
        gone = [self.board(ats, token) for ats, token in DETACHED]
        kept = [self.board("greenhouse", "examplebig"), self.board("lever", "intuit"),
                self.board("workday", "netflix.wd1/Netflix")]
        before = self.db.execute("SELECT count(*) FROM board").fetchone()[0]
        self.db.executescript(SQL)
        actives = dict(self.db.execute("SELECT board_id, active FROM board"))
        self.assertEqual([actives[b] for b in gone], [0] * len(DETACHED))
        self.assertEqual([actives[b] for b in kept], [1, 1, 1])
        self.assertEqual(self.db.execute("SELECT count(*) FROM board").fetchone()[0], before)
        events = self.events()
        self.assertEqual([e["entity_id"] for e in events], sorted(gone))
        self.assertEqual({e["actor"] for e in events}, {"system"})
        whys = [json.loads(e["detail"])["why"] for e in events]
        self.assertTrue(all(w.startswith(("wrong board match", "dead token")) for w in whys), whys)

    def test_running_it_twice_changes_nothing_more(self):
        bid = self.board("greenhouse", "shein")
        self.db.executescript(SQL)
        self.db.executescript(SQL)
        self.assertEqual(self.db.execute("SELECT active FROM board WHERE board_id = ?", (bid,)).fetchone()[0], 0)
        self.assertEqual(len(self.events()), 1)

    def test_the_big_employer_table_takes_a_band_a_link_or_none_and_refuses_a_bad_one(self):
        cid = seed_company(self.db, "Examplebig")
        at = "2026-12-21T22:00:00Z"
        self.db.execute("INSERT INTO big_employer(company_id, headcount_low, careers_system, careers_url, added_at, "
                        "updated_at) VALUES (?, 10000, 'own site', 'https://careers.examplebig.com', ?, ?)", (cid, at, at))
        other = seed_company(self.db, "Examplebig Two")
        self.db.execute("INSERT INTO big_employer(company_id, headcount_low, careers_system, careers_url, added_at, "
                        "updated_at) VALUES (?, 300, 'not identified', NULL, ?, ?)", (other, at, at))
        third = seed_company(self.db, "Examplebig Three")
        for low, url in ((500, "https://x.example"), (1000, "ftp://x.example")):
            with self.assertRaises(sqlite3.IntegrityError):
                self.db.execute("INSERT INTO big_employer(company_id, headcount_low, careers_system, careers_url, "
                                "added_at, updated_at) VALUES (?, ?, '', ?, ?, ?)", (third, low, url, at, at))


if __name__ == "__main__":
    unittest.main()
