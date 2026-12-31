"""Migration 0024 (#351): `own_sent`, `touch.answered_at` and `sender_account.sent_cursor`.

The store is built to version 23 with a touch and an account, then migrated to the latest. Only adds: every old row
keeps its values."""
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from outreach.store.migrate import latest_version, migrate, migration_files

T = "2026-12-17T05:00:00Z"


def store_at_23(case: unittest.TestCase) -> sqlite3.Connection:
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    old = Path(tmp.name)
    for version, _name, path in migration_files():
        if version <= 23:
            shutil.copy(path, old / path.name)
    conn = sqlite3.connect(":memory:", isolation_level=None)
    case.addCleanup(conn.close)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    assert migrate(conn, old) == 23
    return conn


class OwnSentMigrationTest(unittest.TestCase):
    def setUp(self):
        self.db = store_at_23(self)
        company = self.db.execute("INSERT INTO company(name, status_at, created_at) VALUES ('Acme', ?, ?)",
                                  (T, T)).lastrowid
        self.person = self.db.execute(
            "INSERT INTO person(company_id, name, role_kind, email, channel, added_by, created_at, updated_at) "
            "VALUES (?, 'P', 'engineer', 'p@acme.test', 'email', 'owner', ?, ?)", (company, T, T)).lastrowid
        self.touch = self.db.execute("INSERT INTO touch(person_id, origin, created_at, updated_at) "
                                     "VALUES (?, 'sender', ?, ?)", (self.person, T, T)).lastrowid
        self.account = self.db.execute(
            "INSERT INTO sender_account(address, kind, history_id, created_at, updated_at) "
            "VALUES ('a@example.com', 'gmail', '123', ?, ?)", (T, T)).lastrowid

    def own(self, msg_id: str = "m1", **changes) -> int:
        row = {"account_id": self.account, "msg_id": msg_id, "rfc_message_id": "<x@example.com>", "thread_id": "t1",
               "to_addr": "p@acme.test", "subject": "Re: hi", "sent_at": T, "touch_id": self.touch,
               "person_id": self.person, "match": "thread", "status": "answered", **changes}
        names = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        return self.db.execute(f"INSERT INTO own_sent({names}) VALUES ({marks})", tuple(row.values())).lastrowid

    def test_migration_0024_adds_own_sent_and_answered_at(self):
        before_touch = dict(self.db.execute("SELECT * FROM touch").fetchone())
        before_account = dict(self.db.execute("SELECT * FROM sender_account").fetchone())
        self.assertEqual(migrate(self.db), latest_version())
        touch = dict(self.db.execute("SELECT * FROM touch").fetchone())
        account = dict(self.db.execute("SELECT * FROM sender_account").fetchone())
        self.assertIsNone(touch.pop("answered_at"))
        self.assertEqual(account.pop("sent_cursor"), "")
        self.assertEqual(touch, before_touch)
        self.assertEqual(account, before_account)
        self.own()
        with self.assertRaises(sqlite3.IntegrityError):  # one row per message per mailbox
            self.own()
        self.own("m2")

    def test_own_sent_checks_its_values(self):
        migrate(self.db)
        for bad in ({"match": "guess"}, {"status": "maybe"}, {"sent_at": "2026-12-17"}, {"to_addr": None},
                    {"account_id": 999}):
            with self.subTest(bad=bad), self.assertRaises(sqlite3.IntegrityError):
                self.own("bad", **bad)
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("UPDATE touch SET answered_at = '2026-12-17' WHERE touch_id = ?", (self.touch,))
        self.db.execute("UPDATE touch SET answered_at = ? WHERE touch_id = ?", (T, self.touch))


if __name__ == "__main__":
    unittest.main()
