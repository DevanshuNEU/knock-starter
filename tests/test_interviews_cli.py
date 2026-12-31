"""`python -m outreach.interviews questions` (#349): the dry run. It opens the store read only, prints the questions
the Jobs page would ask, and writes nothing."""
import contextlib
import io
import os
import unittest
from unittest import mock

import live_checkout

from outreach.interviews.__main__ import main
from tests import apiseed as seed
from tests.interviewseed import mock_root, staffed
from tests.storetest import fresh_store


class CliTest(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_store()
        self.addCleanup(self.conn.close)
        self.db = self.conn.execute("PRAGMA database_list").fetchone()["file"]

    def run_cli(self, root, *args):
        out = io.StringIO()
        env = {"OUTREACH_INTERVIEW_DIR": str(root), "OUTREACH_DB": self.db}
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out):
            code = main(["questions", *args])
        return code, out.getvalue()

    def test_prints_each_question_and_writes_nothing(self):
        staffed(self.conn, "Corvia")
        staffed(self.conn, "Sunbury")
        staffed(self.conn, "Sunbury, Inc.")
        seed.company(self.conn, "Stanhope")
        before = self.conn.total_changes
        code, text = self.run_cli(mock_root(("corvia", None), ("sunbury", None), ("stanhope", None),
                                            ("akraya", None)))
        self.assertEqual(code, 0)
        self.assertEqual(text.splitlines(), [
            "Interviewing at Corvia? A yes closes Corvia as Interviewing.",
            "Interviewing at Sunbury? Which one? Sunbury (1 person, not emailed yet); Sunbury, Inc. (1 person, not emailed yet).",
            "No question: akraya, stanhope (no company in Knock with people on it).",
            "Read only, nothing saved.",
        ])
        self.assertEqual(self.conn.total_changes, before)

    def test_nothing_to_ask(self):
        code, text = self.run_cli(mock_root())
        self.assertEqual((code, text.splitlines()), (0, ["No questions.", "Read only, nothing saved."]))

    def test_reads_a_store_one_migration_behind(self):
        staffed(self.conn, "Corvia")
        self.conn.execute("DROP TABLE interview_answer")
        self.conn.execute("PRAGMA user_version = 22")
        code, text = self.run_cli(mock_root(("corvia", None)))
        self.assertEqual(code, 0)
        self.assertEqual(text.splitlines()[0], "Interviewing at Corvia? A yes closes Corvia as Interviewing.")

    def test_the_live_store_is_refused_outside_the_live_checkout(self):
        from outreach.store.db import DEFAULT_PATH
        out = io.StringIO()
        env = {"OUTREACH_INTERVIEW_DIR": str(mock_root()), "OUTREACH_DB": DEFAULT_PATH}
        # is_live is pinned false so the test reads the same in a worktree and in the live checkout.
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), \
                mock.patch.object(live_checkout, "is_live", return_value=False), \
                mock.patch("outreach.interviews.__main__.sqlite3.connect") as connect:
            with self.assertRaises(SystemExit) as stop:
                main(["questions"])
        self.assertIn("live checkout", str(stop.exception))
        connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
