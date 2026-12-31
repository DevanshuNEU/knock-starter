"""His interview outcomes file (job plan step 2): reading it, the dry run's plan, applying it once, and
`python -m outreach.interviews record`. Scratch store, made-up companies, a temp file; never the private one."""
import contextlib
import io
import os
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

import live_checkout

from outreach.interviews.__main__ import main
from outreach.interviews.outcomes import OutcomesError, apply, parse, plan
from outreach.interviews.records import interview_companies
from outreach.store import transaction
from tests import apiseed as s
from tests.storetest import fresh_store

NOW = "2026-12-21T18:00:00Z"


def toml(text: str) -> str:
    return textwrap.dedent(text).strip() + "\n"


ONE = toml("""
    [[interview]]
    company = "Fernvale"
    channel = "note or referral"
    stage = "first call"
    source = "prep brief"
    first_call = 2026-12-14
""")


class ParseTest(unittest.TestCase):
    def test_plain_words_become_stored_codes(self):
        got = parse(toml("""
            [[merge]]
            keep = "Fernvale"
            lose = "fernvale labs"
            lose_id = 7

            [[interview]]
            company = "Fernvale"
            company_id = 3
            channel = "Cold email"
            stage = "past first call"
            outcome = "  Next is the founders  "
            source = "prep brief"
            first_call = "2026-12-14"
            new_company = false
        """))
        self.assertEqual((got.merges[0].keep.name, got.merges[0].lose.name, got.merges[0].lose.company_id),
                         ("Fernvale", "fernvale labs", 7))
        e = got.interviews[0]
        self.assertEqual((e.ref.name, e.ref.company_id, e.channel, e.stage, e.outcome, e.first_call_on, e.new_company),
                         ("Fernvale", 3, "cold_email", "past_first_call", "Next is the founders", "2026-12-14", False))

    def test_every_problem_is_listed_at_once(self):
        with self.assertRaises(OutcomesError) as caught:
            parse(toml("""
                [extra]
                x = 1

                [[merge]]
                keep = "Fernvale"

                [[interview]]
                company = "Fernvale"
                channel = "carrier pigeon"
                stage = "first call"
                first_call = "next week"
                colour = "blue"
            """))
        self.assertEqual(caught.exception.problems, [
            "Unknown section 'extra': the file holds only [[merge]] and [[interview]] entries.",
            "merge 1: give lose (a company name) or lose_id.",
            "interview 1 (Fernvale): unknown key 'colour'.",
            "interview 1 (Fernvale): channel 'carrier pigeon' is not one of: inbound, note or referral, application, "
            "cold email.",
            "interview 1 (Fernvale): source is missing.",
            "interview 1 (Fernvale): first_call must be a date such as 2026-12-14, got 'next week'.",
        ])

    def test_bad_toml_says_so(self):
        with self.assertRaises(OutcomesError) as caught:
            parse("[[interview]\n")
        self.assertTrue(caught.exception.problems[0].startswith("The outcomes file is not valid TOML"))


class PlanApplyTest(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_store()
        self.addCleanup(self.conn.close)

    def run_apply(self, text: str):
        with transaction(self.conn):
            return apply(self.conn, parse(text), now=NOW)

    def test_a_record_is_planned_then_written_once_with_its_event(self):
        co = s.company(self.conn, "Fernvale")
        p = plan(self.conn, parse(ONE))
        self.assertEqual(p.problems, [])
        self.assertEqual(p.lines, [f"Record Fernvale (#{co}): note or referral, first call, first call Dec 14, 2026."])
        self.assertEqual((p.interviews_before, p.interviews_after, p.changes), (0, 1, 1))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM interview_record").fetchone()[0], 0)  # read only
        self.run_apply(ONE)
        row = self.conn.execute("SELECT * FROM interview_record").fetchone()
        self.assertEqual((row["company_id"], row["channel"], row["stage"], row["source"], row["first_call_on"],
                          row["recorded_at"], row["revision"]),
                         (co, "note_or_referral", "first_call", "prep brief", "2026-12-14", NOW, 1))
        ev = self.conn.execute("SELECT actor, idempotency_key, company_id FROM event "
                               "WHERE kind = 'interview_recorded'").fetchall()
        self.assertEqual([tuple(e) for e in ev], [("owner", f"interview-record:{co}:1", co)])
        # A second run changes nothing.
        again = self.run_apply(ONE)
        self.assertEqual((again.changes, again.lines), (0, [f"No change: Fernvale (#{co})."]))
        self.assertEqual(self.conn.execute("SELECT revision FROM interview_record").fetchone()[0], 1)

    def test_a_changed_entry_updates_the_record_and_says_what_moved(self):
        co = s.company(self.conn, "Fernvale")
        self.run_apply(ONE)
        changed = ONE.replace('stage = "first call"', 'stage = "rejected"\noutcome = "Wants more years"')
        p = self.run_apply(changed)
        self.assertEqual(p.lines, [f"Update Fernvale (#{co}): stage first call to rejected; outcome '' to "
                                   f"'Wants more years'."])
        row = self.conn.execute("SELECT stage, outcome, revision FROM interview_record").fetchone()
        self.assertEqual(tuple(row), ("rejected", "Wants more years", 2))

    def test_two_closed_duplicates_merge_and_count_once(self):
        keep = s.company(self.conn, "Brindle", "closed", close_reason="interview")
        lose = s.company(self.conn, "brindle ai", "closed", close_reason="interview")
        self.assertEqual(len(interview_companies(self.conn)), 2)
        text = toml(f"""
            [[merge]]
            keep = "Brindle"
            lose = "brindle ai"
            lose_id = {lose}

            [[interview]]
            company = "brindle ai"
            channel = "application"
            stage = "rejected"
            source = "year review"
        """)
        p = plan(self.conn, parse(text))
        self.assertEqual(p.problems, [])
        self.assertEqual(p.lines[0], f"Merge brindle ai (#{lose}) into Brindle (#{keep}).")
        self.assertEqual(p.lines[1], f"Record Brindle (#{keep}): application, rejected, no first call date.")
        self.assertEqual((p.interviews_before, p.interviews_after), (2, 1))
        self.run_apply(text)
        merged = self.conn.execute("SELECT merged_into, status FROM company WHERE company_id = ?", (lose,)).fetchone()
        self.assertEqual(tuple(merged), (keep, "removed"))
        self.assertEqual([c.company_id for c in interview_companies(self.conn)], [keep])
        self.assertEqual(self.conn.execute("SELECT company_id FROM interview_record").fetchone()[0], keep)
        again = plan(self.conn, parse(text))
        self.assertEqual(again.lines[0], f"No change: brindle ai is already part of Brindle (#{keep}).")
        self.assertEqual(again.changes, 0)

    def test_a_merge_of_a_company_still_open_is_refused_and_nothing_is_written(self):
        s.company(self.conn, "Brindle", "closed", close_reason="interview")
        s.company(self.conn, "Brindle Two", "working")
        text = toml("""
            [[merge]]
            keep = "Brindle"
            lose = "Brindle Two"
        """) + ONE
        s.company(self.conn, "Fernvale")
        with self.assertRaises(OutcomesError) as caught:
            self.run_apply(text)
        self.assertIn("this file merges only two closed companies", caught.exception.problems[0])
        self.assertIn("Brindle Two", caught.exception.problems[0])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM interview_record").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM company WHERE merged_into IS NOT NULL").fetchone()[0], 0)

    def test_names_resolve_to_exactly_one_company_or_the_file_must_say_which(self):
        a = s.company(self.conn, "Tarnwell")
        s.company(self.conn, "Tarnwell, Inc.")
        consult = s.company(self.conn, "quillon.ai")
        p = plan(self.conn, parse(toml("""
            [[interview]]
            company = "Tarnwell"
            channel = "inbound"
            stage = "first call"
            source = "x"

            [[interview]]
            company = "Nowhere Works"
            channel = "inbound"
            stage = "first call"
            source = "x"

            [[interview]]
            company = "Quillon AI"
            channel = "inbound"
            stage = "first call"
            source = "x"

            [[interview]]
            company = "Somebody Else"
            company_id = 1
            channel = "inbound"
            stage = "first call"
            source = "x"
        """)))
        self.assertEqual(len(p.problems), 3)
        self.assertIn("2 companies in Knock are named Tarnwell", p.problems[0])
        self.assertIn(f"Tarnwell (#{a})", p.problems[0])
        self.assertIn("no company in Knock is named Nowhere Works", p.problems[1])
        self.assertIn("company 1 is", p.problems[2])
        self.assertEqual(p.lines, [f"Record quillon.ai (#{consult}): inbound, first call, no first call date."])

    def test_one_company_twice_in_the_file_is_refused(self):
        co = s.company(self.conn, "Fernvale")
        p = plan(self.conn, parse(ONE + ONE.replace('company = "Fernvale"', f'company_id = {co}')))
        self.assertEqual(len(p.problems), 1)
        self.assertIn("is in the file twice", p.problems[0])

    def test_a_new_company_is_added_by_hand_not_pursued_then_recorded(self):
        text = toml("""
            [[interview]]
            company = "Ashgrove Staffing"
            channel = "inbound"
            stage = "first call"
            source = "prep brief"
            new_company = true
        """)
        p = plan(self.conn, parse(text))
        self.assertEqual(p.lines, ["Add Ashgrove Staffing to Knock as a company it does not pursue, and record it: "
                                   "inbound, first call, no first call date."])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM company WHERE name = 'Ashgrove Staffing'")
                         .fetchone()[0], 0)
        self.run_apply(text)
        co = self.conn.execute("SELECT company_id, status FROM company WHERE name = 'Ashgrove Staffing'").fetchone()
        self.assertEqual(co["status"], "candidate")
        tier = self.conn.execute("SELECT tier FROM work_tier WHERE company_id = ?", (co["company_id"],)).fetchone()
        self.assertEqual(tier[0], 3)  # known, never worked unless promoted
        self.assertEqual(self.conn.execute("SELECT company_id FROM interview_record").fetchone()[0], co["company_id"])
        again = self.run_apply(text)  # the name finds the company now: nothing new
        self.assertEqual(again.changes, 0)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM company WHERE name = 'Ashgrove Staffing'")
                         .fetchone()[0], 1)

    def test_applying_never_closes_a_company_or_touches_an_email(self):
        co = s.company(self.conn, "Fernvale", "working")
        touch = s.touch(self.conn, s.person(self.conn, co, "Person A"))
        s.message(self.conn, touch, 0, "approved")
        s.message(self.conn, s.touch(self.conn, s.person(self.conn, co, "Person B")), 0, "drafted")
        before = [tuple(r) for r in self.conn.execute("SELECT message_id, state, revision FROM message")]
        self.run_apply(ONE)
        self.assertEqual([tuple(r) for r in self.conn.execute("SELECT message_id, state, revision FROM message")],
                         before)
        row = self.conn.execute("SELECT status, paused_at, revision FROM company WHERE company_id = ?", (co,)).fetchone()
        self.assertEqual(tuple(row), ("working", None, 1))


class CliTest(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_store()
        self.addCleanup(self.conn.close)
        self.db = self.conn.execute("PRAGMA database_list").fetchone()["file"]
        folder = Path(tempfile.mkdtemp(prefix="outcomes-file-test-"))
        self.file = folder / "outcomes.toml"

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"OUTREACH_DB": self.db, "OUTREACH_INTERVIEW_OUTCOMES": str(self.file)}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["record", *args])
        return code, out.getvalue(), err.getvalue()

    def test_the_dry_run_prints_the_changes_and_writes_nothing(self):
        co = s.company(self.conn, "Fernvale")
        self.file.write_text(ONE, encoding="utf-8")
        before = self.conn.total_changes
        code, out, err = self.run_cli()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines(), [
            f"Record Fernvale (#{co}): note or referral, first call, first call Dec 14, 2026.",
            "Interviews counted: 0 now, 1 after.",
            "1 change. Dry run, nothing saved. Run again with --apply to save them.",
        ])
        self.assertEqual(self.conn.total_changes, before)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM interview_record").fetchone()[0], 0)

    def test_apply_saves_and_a_second_run_changes_nothing(self):
        co = s.company(self.conn, "Fernvale")
        self.file.write_text(ONE, encoding="utf-8")
        code, out, _ = self.run_cli("--apply")
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[-1], "Saved 1 change.")
        self.assertEqual(self.conn.execute("SELECT company_id FROM interview_record").fetchone()[0], co)
        code, out, _ = self.run_cli("--apply")
        self.assertEqual((code, out.splitlines()), (0, [f"No change: Fernvale (#{co}).",
                                                        "Interviews counted: 1 now, 1 after.", "Nothing to change."]))
        code, out, _ = self.run_cli("--file", str(self.file))
        self.assertEqual(out.splitlines()[-1], "0 changes. Dry run, nothing saved.")

    def test_a_problem_stops_the_run_with_exit_1(self):
        self.file.write_text(ONE, encoding="utf-8")  # no company named Fernvale
        code, out, err = self.run_cli("--apply")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("no company in Knock is named Fernvale", err)
        self.assertTrue(err.rstrip().endswith("Nothing was saved."))
        code, _, err = self.run_cli()
        self.assertEqual(code, 1)
        self.assertTrue(err.rstrip().endswith("Nothing can be saved until these are fixed."))

    def test_a_missing_file_says_where_it_looked(self):
        code, _, err = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn(f"Could not read the outcomes file at {self.file}", err)

    def test_the_live_store_is_refused_outside_the_live_checkout(self):
        from outreach.store.db import DEFAULT_PATH
        self.file.write_text(ONE, encoding="utf-8")
        with mock.patch.dict(os.environ, {"OUTREACH_DB": DEFAULT_PATH}), \
                mock.patch.object(live_checkout, "is_live", return_value=False), \
                self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            main(["record", "--file", str(self.file), "--apply"])
