"""Migration 0022 (#321, #9 ruling 2026-11-26): `message.new_thread` and `touch.rehomed_at`.

The store is built to version 21 with messages in every state, then migrated to the latest."""
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from outreach.store.migrate import latest_version, migrate, migration_files

T = "2026-11-26T05:00:00Z"


def store_at_21(case: unittest.TestCase) -> sqlite3.Connection:
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    old = Path(tmp.name)
    for version, _name, path in migration_files():
        if version <= 21:
            shutil.copy(path, old / path.name)
    conn = sqlite3.connect(":memory:", isolation_level=None)
    case.addCleanup(conn.close)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    assert migrate(conn, old) == 21
    return conn


class RehomedFollowupsMigrationTest(unittest.TestCase):
    def setUp(self):
        self.db = store_at_21(self)
        company = self.db.execute("INSERT INTO company(name, status_at, created_at) VALUES ('Acme', ?, ?)",
                                  (T, T)).lastrowid
        person = self.db.execute(
            "INSERT INTO person(company_id, name, role_kind, email, channel, added_by, created_at, updated_at) "
            "VALUES (?, 'P', 'engineer', 'p@acme.test', 'email', 'owner', ?, ?)", (company, T, T)).lastrowid
        self.touch = self.db.execute("INSERT INTO touch(person_id, origin, created_at, updated_at) "
                                     "VALUES (?, 'sender', ?, ?)", (person, T, T)).lastrowid
        self.message = self.db.execute(
            "INSERT INTO message(touch_id, seq, state, subject, body, created_at, updated_at) "
            "VALUES (?, 0, 'drafted', 's', 'b', ?, ?)", (self.touch, T, T)).lastrowid

    def test_every_existing_row_keeps_its_values_and_gets_the_defaults(self):
        before_message = dict(self.db.execute("SELECT * FROM message").fetchone())
        before_touch = dict(self.db.execute("SELECT * FROM touch").fetchone())
        self.assertEqual(migrate(self.db), latest_version())
        message = dict(self.db.execute("SELECT * FROM message").fetchone())
        touch = dict(self.db.execute("SELECT * FROM touch").fetchone())
        self.assertEqual(message.pop("new_thread"), 0)
        message.pop("approved_to")  # 0038's column, checked in test_approved_address_migration
        self.assertIsNone(touch.pop("rehomed_at"))
        self.assertIsNone(touch.pop("answered_at"))  # migration 0024 (#351)
        self.assertEqual(message, {k: v for k, v in before_message.items()})
        self.assertEqual(touch, before_touch)

    def test_new_thread_is_zero_or_one_and_rehomed_at_is_a_canonical_time(self):
        migrate(self.db)
        self.db.execute("UPDATE message SET new_thread = 1 WHERE message_id = ?", (self.message,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("UPDATE message SET new_thread = 2 WHERE message_id = ?", (self.message,))
        self.db.execute("UPDATE touch SET rehomed_at = ? WHERE touch_id = ?", (T, self.touch))
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("UPDATE touch SET rehomed_at = '2026-11-26' WHERE touch_id = ?", (self.touch,))


if __name__ == "__main__":
    unittest.main()
