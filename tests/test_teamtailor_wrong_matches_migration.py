"""Migration 0026: the five wrong Teamtailor matches stop being read, each with an event that says why, no row deleted."""
import json
import unittest

from outreach.store.migrate import MIGRATIONS_DIR
from tests.storetest import fresh_store, seed_board, seed_company

SQL = (MIGRATIONS_DIR / "0026_teamtailor_wrong_matches_off.sql").read_text()
WRONG = ("atlassian", "intel", "quora", "duckduckgo", "ellipsis")


class TeamtailorWrongMatchesMigrationTest(unittest.TestCase):
    def setUp(self):
        self.db = fresh_store()
        self.addCleanup(self.db.close)

    def board(self, ats, token):
        cid = seed_company(self.db, f"{ats} {token}")
        return seed_board(self.db, cid, ats=ats, token=token)

    def row(self, bid):
        return self.db.execute("SELECT * FROM board WHERE board_id = ?", (bid,)).fetchone()

    def events(self):
        return self.db.execute("SELECT entity, entity_id, kind, actor, detail FROM event "
                               "WHERE kind = 'board_detached' ORDER BY entity_id").fetchall()

    def test_the_five_go_inactive_with_a_reason_and_nothing_else_changes(self):
        wrong = [self.board("teamtailor", t) for t in WRONG]
        onpay = self.board("teamtailor", "careers.onpay.com")
        intel_gh = self.board("greenhouse", "intel")
        boards_before = self.db.execute("SELECT count(*) FROM board").fetchone()[0]
        self.db.executescript(SQL)
        self.assertEqual([self.row(b)["active"] for b in wrong], [0] * 5)
        self.assertEqual((self.row(onpay)["active"], self.row(intel_gh)["active"]), (1, 1))
        self.assertEqual(self.db.execute("SELECT count(*) FROM board").fetchone()[0], boards_before)
        events = self.events()
        self.assertEqual([e["entity_id"] for e in events], sorted(wrong))
        for e in events:
            self.assertEqual((e["entity"], e["actor"]), ("board", "system"))
            self.assertIn("answers 404", json.loads(e["detail"])["why"])
        self.assertIn("quora.teamtailor.com", json.loads(events[WRONG.index("quora")]["detail"])["why"])

    def test_running_it_twice_changes_nothing_more(self):
        bid = self.board("teamtailor", "intel")
        self.db.executescript(SQL)
        self.db.executescript(SQL)
        self.assertEqual(self.row(bid)["active"], 0)
        self.assertEqual(len(self.events()), 1)

    def test_a_store_without_them_changes_nothing(self):
        bid = self.board("teamtailor", "nordhealth")
        self.db.executescript(SQL)
        self.assertEqual(self.row(bid)["active"], 1)
        self.assertEqual(self.events(), [])


if __name__ == "__main__":
    unittest.main()
