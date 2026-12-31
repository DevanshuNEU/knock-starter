"""The `lead_post` table and its helpers (#341, #9 founder posts ruling 2026-11-30)."""
import sqlite3
import unittest

from outreach.leads.store import LeadIn, insert_lead, match_company, set_status, text_hash
from tests.storetest import fresh_store

T = "2026-11-30T15:00:00Z"
POST = ("We're hiring! Remote frontend role for someone who ships fast with AI. You'll build UI, turn ideas into "
        "working screens, and clean up what the agent gets wrong. Interested? DM me with one thing you've built.")


def clip(key: str, handle: str, text: str = POST) -> LeadIn:
    return LeadIn(source="x_clip", source_key=key, url=f"https://x.com/{handle}/status/{key}",
                  post_url=f"https://x.com/{handle}/status/{key}", title=text[:40], text=text, author_handle=handle)


class LeadStoreTest(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_store()
        self.addCleanup(self.conn.close)

    def add(self, lead: LeadIn, warning: str = "") -> int | None:
        return insert_lead(self.conn, lead, verdict="fit", why="You picked it.", warning=warning, now=T)

    def test_migration_creates_a_strict_lead_post(self):
        strict = {r[1]: r[5] for r in self.conn.execute("PRAGMA table_list")}
        self.assertEqual(strict.get("lead_post"), 1)
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("INSERT INTO lead_post(source, source_key, url, title, text, first_seen_at, verdict, why) "
                              "VALUES ('x', 'k', 'https://a.b', 't', '', ?, 'fit', 'w')", (T,))

    def test_insert_twice_returns_none(self):
        self.assertIsNotNone(self.add(clip("1", "madeupcoder")))
        self.assertIsNone(self.add(clip("1", "madeupcoder")))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM lead_post").fetchone()[0], 1)

    def test_copy_of_another_authors_post_is_marked(self):
        first = self.add(clip("1", "madeupcoder"))
        second = self.add(clip("2", "virellevirelle"), warning="")
        row = self.conn.execute("SELECT copy_of, warning FROM lead_post WHERE id = ?", (second,)).fetchone()
        self.assertEqual(row["copy_of"], first)
        self.assertIn("Copy of @madeupcoder's post.", row["warning"])

    def test_same_author_repost_is_not_a_copy(self):
        self.add(clip("1", "madeupcoder"))
        again = self.add(clip("2", "madeupcoder"))
        self.assertIsNone(self.conn.execute("SELECT copy_of FROM lead_post WHERE id = ?", (again,)).fetchone()[0])

    def test_copy_ignores_links_handles_and_spacing(self):
        self.assertEqual(text_hash(POST), text_hash("  " + POST.upper() + " https://t.co/abc @someone"))
        self.assertIsNone(text_hash("We're hiring!"))

    def test_match_company_by_domain(self):
        company = self.conn.execute("INSERT INTO company(name, status_at, created_at) VALUES ('Latent', ?, ?)",
                                    (T, T)).lastrowid
        self.conn.execute("INSERT INTO evidence(company_id, fact, value, confidence, source_kind, recorded_at) "
                          "VALUES (?, 'domain', 'runlatent.ai', 'estimate', 'other', ?)", (company, T))
        self.assertEqual(match_company(self.conn, "https://www.runlatent.ai/careers"), company)
        self.assertIsNone(match_company(self.conn, "https://elsewhere.ai"))
        self.assertIsNone(match_company(self.conn, None))

    def test_set_status(self):
        lead = self.add(clip("1", "madeupcoder"))
        self.assertTrue(set_status(self.conn, lead, "dm_sent", T))
        row = self.conn.execute("SELECT status, status_at FROM lead_post WHERE id = ?", (lead,)).fetchone()
        self.assertEqual((row["status"], row["status_at"]), ("dm_sent", T))
        self.assertTrue(set_status(self.conn, lead, "new", T))
        self.assertIsNone(self.conn.execute("SELECT status_at FROM lead_post WHERE id = ?", (lead,)).fetchone()[0])
        self.assertFalse(set_status(self.conn, 999, "skipped", T))


if __name__ == "__main__":
    unittest.main()
