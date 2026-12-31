"""Migration 0029 (#7B): board is rebuilt to take two new kinds, careers_site and jobvite, keeping every row and every
reference to it; source_read, source_stop and robots_txt are added empty."""
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from outreach.store.migrate import latest_version, migrate, migration_files

T1 = "2026-12-01T10:00:00Z"


class BigCompanyReadersMigrationTest(unittest.TestCase):
    def old_store(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old = Path(tmp.name)
        for version, _name, path in migration_files():
            if version <= 28:
                shutil.copy(path, old / path.name)
        conn = sqlite3.connect(":memory:", isolation_level=None)
        self.addCleanup(conn.close)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.row_factory = sqlite3.Row
        self.assertEqual(migrate(conn, old), 28)
        return conn

    def test_boards_and_everything_that_refers_to_them_survive(self):
        conn = self.old_store()
        company = conn.execute("INSERT INTO company(name, status_at, created_at) VALUES ('Globex', ?, ?)",
                               (T1, T1)).lastrowid
        board = conn.execute(
            "INSERT INTO board(company_id, ats, token, last_read, last_read_at, error_streak, streak_since, "
            "last_error, etag, created_at, last_good_read_at) VALUES (?, 'workday', 'globex.wd12/globex_careers', "
            "'error', ?, 3, ?, 'HTTP 429', '\"A\"', ?, ?)", (company, T1, T1, T1, T1)).lastrowid
        conn.execute("INSERT INTO posting(company_id, board_id, source_key, title, first_seen_at, last_seen_at) "
                     "VALUES (?, ?, 'workday:globex.wd12/globex_careers:/job/X/Y_R1', 'Software Engineer', ?, ?)",
                     (company, board, T1, T1))
        run = conn.execute("INSERT INTO job_run(job, started_at) VALUES ('read_boards', ?)", (T1,)).lastrowid
        conn.execute("INSERT INTO board_read(board_id, run_id, at, result, error) VALUES (?, ?, ?, 'error', 'x')",
                     (board, run, T1))
        before = dict(conn.execute("SELECT * FROM board").fetchone())

        self.assertEqual(migrate(conn), latest_version())

        self.assertEqual(dict(conn.execute("SELECT * FROM board").fetchone()), before)
        self.assertEqual(conn.execute("SELECT count(*) FROM posting p JOIN board b USING (board_id)").fetchone()[0], 1)
        self.assertEqual(conn.execute("SELECT count(*) FROM board_read r JOIN board b USING (board_id)").fetchone()[0],
                         1)
        self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertIsNotNone(conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = 'board_company'").fetchone())
        for ats, token in (("careers_site", "careers.initech.example"), ("jobvite", "acme"), ("greenhouse", "acme")):
            conn.execute("INSERT INTO board(company_id, ats, token, created_at) VALUES (?, ?, ?, ?)",
                         (company, ats, token, T1))
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO board(company_id, ats, token, created_at) VALUES (?, 'monster', 'x', ?)",
                         (company, T1))
        with self.assertRaises(sqlite3.IntegrityError):  # references are still enforced on the rebuilt table
            conn.execute("INSERT INTO posting(company_id, board_id, source_key, title, first_seen_at, last_seen_at) "
                         "VALUES (?, 999, 'greenhouse:x:1', 'x', ?, ?)", (company, T1, T1))
        for table in ("source_read", "source_stop", "robots_txt"):
            self.assertEqual(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    def test_a_source_read_row_keeps_fails_and_outage_together(self):
        conn = self.old_store()
        migrate(conn)
        company = conn.execute("INSERT INTO company(name, status_at, created_at) VALUES ('Initech', ?, ?)",
                               (T1, T1)).lastrowid
        board = conn.execute("INSERT INTO board(company_id, ats, token, created_at) VALUES (?, 'careers_site', "
                             "'careers.initech.example', ?)", (company, T1)).lastrowid
        with self.assertRaises(sqlite3.IntegrityError):  # failing, but no outage start
            conn.execute("INSERT INTO source_read(board_id, reader, stop_key, fails) "
                         "VALUES (?, 'careers_site', 'careers.initech.example', 1)", (board,))
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO source_read(board_id, reader, stop_key) VALUES (?, 'monster', 'x')", (board,))
        conn.execute("INSERT INTO source_read(board_id, reader, stop_key, fails, out_at) "
                     "VALUES (?, 'careers_site', 'careers.initech.example', 1, ?)", (board, T1))


if __name__ == "__main__":
    unittest.main()
