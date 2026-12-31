"""Migration 0020 (#318, #9 subject ruling 2026-11-25): the subject kind of a first email.

The store is built to version 19 with messages in every state, then migrated to the latest."""
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from outreach.store.migrate import latest_version, migrate, migration_files

T = "2026-11-25T05:00:00Z"


def store_at_19(case: unittest.TestCase) -> sqlite3.Connection:
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    old = Path(tmp.name)
    for version, _name, path in migration_files():
        if version <= 19:
            shutil.copy(path, old / path.name)
    conn = sqlite3.connect(":memory:", isolation_level=None)
    case.addCleanup(conn.close)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    assert migrate(conn, old) == 19
    return conn


class SubjectKindMigrationTest(unittest.TestCase):
    def setUp(self):
        self.db = store_at_19(self)
        self.company = self.db.execute("INSERT INTO company(name, status_at, created_at) VALUES ('Acme', ?, ?)",
                                       (T, T)).lastrowid
        self.n = 0

    def message(self, state):
        self.n += 1
        person = self.db.execute(
            "INSERT INTO person(company_id, name, role_kind, email, channel, added_by, created_at, updated_at) "
            "VALUES (?, ?, 'engineer', ?, 'email', 'owner', ?, ?)",
            (self.company, f"P{self.n}", f"p{self.n}@acme.test", T, T)).lastrowid
        touch = self.db.execute("INSERT INTO touch(person_id, origin, created_at, updated_at) "
                                "VALUES (?, 'sender', ?, ?)", (person, T, T)).lastrowid
        if state == "sent":
            return self.db.execute(
                "INSERT INTO message(touch_id, seq, state, subject, body, sent_at, rfc_message_id, created_at, "
                "updated_at) VALUES (?, 0, 'sent', 's', 'b', ?, ?, ?, ?)", (touch, T, f"<m{self.n}@x>", T, T)).lastrowid
        mid = self.db.execute("INSERT INTO message(touch_id, seq, state, subject, body, created_at, updated_at) "
                              "VALUES (?, 0, 'drafted', 's', 'b', ?, ?)", (touch, T, T)).lastrowid
        if state == "approved":
            self.db.execute("UPDATE message SET state = 'approved', approved_at = ? WHERE message_id = ?", (T, mid))
        return mid

    def row(self, mid):
        return self.db.execute("SELECT * FROM message WHERE message_id = ?", (mid,)).fetchone()

    def test_every_existing_message_keeps_its_row_and_has_no_kind(self):
        ids = {state: self.message(state) for state in ("drafted", "approved", "sent")}
        before = {mid: dict(self.row(mid)) for mid in ids.values()}
        self.assertEqual(migrate(self.db), latest_version())
        for mid, old in before.items():
            new = dict(self.row(mid))
            self.assertEqual(new.pop("subject_kind"), "")
            new.pop("approved_to", None)  # 0038's column, checked in test_approved_address_migration
            new.pop("new_thread", None)  # 0022's column (#321), checked in test_rehomed_followups_migration
            self.assertEqual(new, old)

    def test_a_draft_takes_a_kind_and_a_bad_one_is_refused(self):
        migrate(self.db)
        mid = self.message("drafted")
        for kind in ("direct", "story", "mixed", ""):
            self.db.execute("UPDATE message SET subject_kind = ? WHERE message_id = ?", (kind, mid))
            self.assertEqual(self.row(mid)["subject_kind"], kind)
        for bad in ("teaser", "Direct", None):
            with self.subTest(bad=bad), self.assertRaises(sqlite3.IntegrityError):
                self.db.execute("UPDATE message SET subject_kind = ? WHERE message_id = ?", (bad, mid))


if __name__ == "__main__":
    unittest.main()
