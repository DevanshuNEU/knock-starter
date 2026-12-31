"""Migration 0038 (#9 audit and security fixes ruling, 2026-12-29): the address each approval was given for.

The store is built to version 37 with approved emails whose people did and did not change, then migrated."""
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from outreach.store.migrate import migrate, migration_files

BEFORE, T, AFTER = "2026-12-28T15:00:00Z", "2026-12-28T16:00:00Z", "2026-12-28T17:00:00Z"
PASS = {"code": "links", "severity": "pass", "title": "Links", "detail": "", "fix": None, "spans": []}


def store_at_37(case: unittest.TestCase) -> sqlite3.Connection:
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    old = Path(tmp.name)
    for version, _name, path in migration_files():
        if version <= 37:
            shutil.copy(path, old / path.name)
    conn = sqlite3.connect(":memory:", isolation_level=None)
    case.addCleanup(conn.close)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    assert migrate(conn, old) == 37
    return conn


class ApprovedAddressMigrationTest(unittest.TestCase):
    def setUp(self):
        self.db = store_at_37(self)
        self.company = self.db.execute("INSERT INTO company(name, status_at, created_at) VALUES ('Acme', ?, ?)",
                                       (T, T)).lastrowid
        self.n = 0

    def approved(self, *events, email="yes", state="approved", priority="normal"):
        """An email approved at T whose person has these `(at, kind, detail)` events. Returns its id."""
        self.n += 1
        address = f"p{self.n}@acme.test" if email == "yes" else None
        person = self.db.execute(
            "INSERT INTO person(company_id, name, role_kind, email, channel, linkedin_reason, added_by, created_at, "
            "updated_at) VALUES (?, ?, 'engineer', ?, ?, ?, 'claude', ?, ?)",
            (self.company, f"P{self.n}", address, "email" if address else "linkedin", None if address else "no_email",
             BEFORE, BEFORE)).lastrowid
        for at, kind, detail in events:
            self.db.execute("INSERT INTO event(at, recorded_at, entity, entity_id, kind, actor, detail) "
                            "VALUES (?, ?, 'person', ?, ?, 'claude', ?)", (at, at, person, kind, json.dumps(detail)))
        touch = self.db.execute("INSERT INTO touch(person_id, origin, created_at, updated_at) "
                                "VALUES (?, 'sender', ?, ?)", (person, T, T)).lastrowid
        mid = self.db.execute("INSERT INTO message(touch_id, seq, state, subject, body, checks, created_at, updated_at) "
                              "VALUES (?, 0, 'drafted', 's', 'b', ?, ?, ?)", (touch, json.dumps([PASS]), T, T)).lastrowid
        if state != "drafted":
            self.db.execute("UPDATE message SET state = 'approved', approved_at = ?, priority = ? WHERE message_id = ?",
                            (T, priority, mid))
        if state == "send_unknown":
            self.db.execute("UPDATE message SET state = 'sending', pending_rfc_id = ?, claimed_at = ? "
                            "WHERE message_id = ?", (f"<c{mid}@x>", T, mid))
            self.db.execute("UPDATE message SET state = 'send_unknown' WHERE message_id = ?", (mid,))
        return mid

    def row(self, mid):
        return dict(self.db.execute("SELECT * FROM message WHERE message_id = ?", (mid,)).fetchone())

    def test_an_unchanged_address_is_saved_and_nothing_else_moves(self):
        added = (BEFORE, "added", {"channel": "email", "email": "provided"})
        notes = (AFTER, "edited", {"notes": {"old": "", "new": "met at a talk"}})
        ids = [self.approved(added), self.approved(added, notes), self.approved(added, state="send_unknown"),
               self.approved(added, state="drafted")]
        before = [self.row(mid) for mid in ids]
        migrate(self.db)
        after = [self.row(mid) for mid in ids]
        self.assertEqual([r.pop("approved_to") for r in after], ["p1@acme.test", "p2@acme.test", "p3@acme.test", None])
        self.assertEqual(after, before)

    def test_a_changed_or_missing_address_goes_back_to_drafts_with_the_reason(self):
        ids = [self.approved((AFTER, "edited", {"email": {"old": "a@acme.test", "new": "p1@acme.test"}})),
               self.approved((AFTER, "updated", {"filled": ["email"], "email": "provided"})),
               self.approved((AFTER, "imported", {"reused": True, "records": []})),
               self.approved((AFTER, "email_bounced", {"email": {"old": "a@acme.test", "new": None}}), email="no"),
               self.approved(email="no", priority="next")]
        migrate(self.db)
        for mid in ids:
            with self.subTest(mid):
                row = self.row(mid)
                self.assertEqual((row["state"], row["approved_to"], row["priority"], row["revision"]),
                                 ("drafted", None, "normal", 2))
                checks = json.loads(row["checks"])
                self.assertEqual([(c["code"], c["severity"]) for c in checks],
                                 [("address_changed", "warn"), ("links", "pass")])
                self.assertEqual(checks[1], PASS)
                self.assertIn("did not go out", checks[0]["detail"])
                events = self.db.execute("SELECT kind, actor, detail FROM event WHERE entity = 'message' "
                                         "AND entity_id = ?", (mid,)).fetchall()
                self.assertEqual([(e["kind"], e["actor"]) for e in events], [("send_blocked", "system")])
                self.assertEqual(json.loads(events[0]["detail"])["codes"], ["address_changed"])


if __name__ == "__main__":
    unittest.main()
