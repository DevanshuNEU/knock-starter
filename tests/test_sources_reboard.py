"""Board addresses that are gone (job plan step 8): `python -m outreach.sources reboard --csv PATH [--dry-run]`.

Made-up companies on a fresh store and CSV files in a temp folder; nothing here reaches the network or the live store.
"""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from outreach.sources import __main__ as cli
from outreach.sources.reboard import ReboardRow, read_rows, reboard
from outreach.store import connect
from outreach.install import install
from tests.storetest import fresh_store, seed_board, seed_company

NOW = "2026-12-22T16:00:00Z"
TABLES = ("company", "board", "posting", "event", "review_item", "company_alias")
HEADER = "board_id,action,new_board,linked_from,why,evidence\n"


def write_csv(text: str, header: str = HEADER) -> Path:
    path = Path(tempfile.mkdtemp(prefix="reboard-test-")) / "reboard.csv"
    path.write_text(header + text, encoding="utf-8")
    return path


def dump(conn) -> dict:
    return {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1")] for t in TABLES}


def dead_board(conn, company_id, ats="ashby", token="examplegone"):
    """A board whose last read failed: the address answers 404."""
    board_id = seed_board(conn, company_id, ats, token)
    conn.execute("UPDATE board SET last_read = 'error', last_read_at = ?, streak_since = ?, error_streak = 9, "
                 "last_error = ? WHERE board_id = ?",
                 ("2026-12-21T00:00:00Z", "2026-11-01T00:00:00Z",
                  f"HTTP 404 from https://api.ashbyhq.com/posting-api/job-board/{token}", board_id))
    return board_id


def open_posting(conn, company_id, board_id, key):
    conn.execute("INSERT INTO posting(company_id, board_id, source_key, title, first_seen_at, last_seen_at) "
                 "VALUES (?, ?, ?, 'Software Engineer', ?, ?)",
                 (company_id, board_id, key, "2026-10-01T00:00:00Z", "2026-10-30T00:00:00Z"))


def replace(board_id, url="https://jobs.ashbyhq.com/examplenew", linked="https://example.test/careers"):
    return ReboardRow(board_id, "replace", "The careers page links the Ashby board.", new_board=url,
                      linked_from=linked)


def detach(board_id, why="wrong_match"):
    return ReboardRow(board_id, "detach", "The board lists another company's jobs.", why=why)


class ReadRowsTests(unittest.TestCase):
    def test_a_replace_and_a_detach_line(self):
        path = write_csv('7,replace,https://jobs.lever.co/examplenew,https://example.test/careers,,"Linked, footer"\n'
                         "8,detach,,,closed,Acquired in 2026 (https://example.test/news)\n")
        a, b = read_rows(path)
        self.assertEqual((a.board_id, a.action, a.new_board, a.linked_from, a.evidence),
                         (7, "replace", "https://jobs.lever.co/examplenew", "https://example.test/careers",
                          "Linked, footer"))
        self.assertEqual((b.board_id, b.action, b.why), (8, "detach", "closed"))

    def test_every_bad_line_is_refused_before_any_write(self):
        cases = {
            "1,replace,,https://example.test/careers,,x\n": "needs new_board and linked_from",
            "1,replace,https://jobs.ashbyhq.com/x,,,x\n": "needs new_board and linked_from",
            "1,replace,https://example.test/jobs,https://example.test/careers,,x\n": "not a board Knock reads",
            "1,detach,,,gone,x\n": "why 'gone'",
            "1,detach,,,closed,\n": "evidence is required",
            "x,detach,,,closed,y\n": "not a number",
            "1,delete,,,,y\n": "not replace, detach or note",
            "1,detach,,,closed,y\n1,detach,,,closed,y\n": "more than one line",
        }
        for text, message in cases.items():
            with self.assertRaisesRegex(ValueError, message, msg=text):
                read_rows(write_csv(text))
        with self.assertRaisesRegex(ValueError, "missing column evidence"):
            read_rows(write_csv("1,detach\n", header="board_id,action\n"))


class ReboardTests(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_store()
        self.company = seed_company(self.conn, "Examplegone")
        self.old = dead_board(self.conn, self.company)
        open_posting(self.conn, self.company, self.old, "ashby:examplegone:1")
        self.conn.commit()

    def board(self, ats, token):
        return self.conn.execute("SELECT * FROM board WHERE ats = ? AND token = ?", (ats, token)).fetchone()

    def test_replace_gives_the_company_the_new_board_and_stops_the_old_one(self):
        report = reboard(self.conn, [replace(self.old)], now=NOW)
        (line,) = report.lines
        self.assertEqual((line.result, line.old, line.new, line.closed_postings),
                         ("replaced", "ashby:examplegone", "ashby:examplenew", 1))
        new = self.board("ashby", "examplenew")
        self.assertEqual((new["company_id"], new["active"], new["found_by"], new["next_read_at"]),
                         (self.company, 1, "careers_page", None))
        old = self.conn.execute("SELECT active FROM board WHERE board_id = ?", (self.old,)).fetchone()
        self.assertEqual(old[0], 0)
        closed = self.conn.execute("SELECT closed_at, close_reason FROM posting WHERE board_id = ?",
                                   (self.old,)).fetchone()
        self.assertEqual(tuple(closed), (NOW, "hand"))
        event = self.conn.execute("SELECT actor, detail FROM event WHERE kind = 'replaced' AND entity_id = ?",
                                  (self.old,)).fetchone()
        detail = json.loads(event["detail"])
        self.assertEqual((event["actor"], detail["new"], detail["linked_from"]),
                         ("claude", "ashby:examplenew", "https://example.test/careers"))
        self.assertIn("careers page links", detail["evidence"])
        self.assertEqual(report.to_json()["counts"], {"replaced": 1})

    def test_a_second_run_changes_nothing(self):
        rows = [replace(self.old)]
        reboard(self.conn, rows, now=NOW)
        before = dump(self.conn)
        again = reboard(self.conn, rows, now="2026-12-23T16:00:00Z")
        self.assertEqual([l.result for l in again.lines], ["unchanged"])
        self.assertEqual(dump(self.conn), before)

    def test_dry_run_writes_nothing_and_counts_the_same(self):
        before = dump(self.conn)
        report = reboard(self.conn, [replace(self.old)], dry_run=True, now=NOW)
        self.assertEqual(([l.result for l in report.lines], report.to_json()["dry_run"]), (["replaced"], True))
        self.assertEqual(dump(self.conn), before)

    def test_detach_stops_the_board_with_the_reason_and_never_deletes(self):
        report = reboard(self.conn, [detach(self.old, "closed")], now=NOW)
        self.assertEqual([(l.result, l.closed_postings) for l in report.lines], [("detached", 1)])
        row = self.conn.execute("SELECT active FROM board WHERE board_id = ?", (self.old,)).fetchone()
        self.assertEqual(row[0], 0)
        event = self.conn.execute("SELECT detail FROM event WHERE kind = 'board_detached' AND entity_id = ?",
                                  (self.old,)).fetchone()
        self.assertEqual(json.loads(event[0])["why"], "closed")
        status = self.conn.execute("SELECT status FROM company WHERE company_id = ?", (self.company,)).fetchone()
        self.assertEqual(status[0], "candidate")  # the company is his call: never closed here

    def test_a_tenant_the_careers_system_closed_stops_with_its_evidence(self):
        # Recruitee's careers-analytics, 2026-12-22: /api/offers/, robots.txt and the front page all answer 403 while
        # the other ten Recruitee boards read. The board stops; the company stays as it is.
        evidence = "Every path answers 403, front page and robots.txt included; the other Recruitee boards read."
        report = reboard(self.conn, [ReboardRow(self.old, "detach", evidence, why="tenant_gone")], now=NOW)
        self.assertEqual([l.result for l in report.lines], ["detached"])
        event = self.conn.execute("SELECT detail FROM event WHERE kind = 'board_detached' AND entity_id = ?",
                                  (self.old,)).fetchone()
        self.assertEqual({k: json.loads(event[0])[k] for k in ("why", "evidence")},
                         {"why": "tenant_gone", "evidence": evidence})
        self.assertEqual(self.conn.execute("SELECT status FROM company WHERE company_id = ?",
                                           (self.company,)).fetchone()[0], "candidate")
        self.assertEqual(read_rows(write_csv(f"{self.old},detach,,,tenant_gone,{evidence.replace(',', ';')}\n"))[0].why,
                         "tenant_gone")

    def test_a_board_whose_jobs_another_board_of_the_company_lists_stops_as_a_duplicate(self):
        report = reboard(self.conn, [ReboardRow(self.old, "detach", "All its jobs are on board 2.", why="duplicate")],
                         now=NOW)
        self.assertEqual([l.result for l in report.lines], ["detached"])

    def test_a_board_that_reads_well_is_never_touched(self):
        self.conn.execute("UPDATE board SET last_read = 'ok', error_streak = 0, last_error = '' WHERE board_id = ?",
                          (self.old,))
        self.conn.commit()
        before = dump(self.conn)
        report = reboard(self.conn, [replace(self.old), ], now=NOW)
        self.assertEqual([l.result for l in report.lines], ["failed"])
        self.assertEqual(dump(self.conn), before)

    def test_a_new_board_of_another_company_never_moves_and_raises_one_merge_question(self):
        # Stream, 2026-12-22: the dead bamboohr board's company is a second row of a company Knock already reads on
        # Ashby. The board stays with its owner; the dead one stops; one merge question asks him if they are one.
        other = seed_company(self.conn, "Exampleother")
        owned = seed_board(self.conn, other, "ashby", "examplenew")
        self.conn.commit()
        report = reboard(self.conn, [replace(self.old)], now=NOW)
        (line,) = report.lines
        self.assertEqual(line.result, "merge")
        self.assertIn("Exampleother", line.note)
        self.assertEqual(self.board("ashby", "examplenew")["company_id"], other)
        self.assertEqual(self.board("ashby", "examplenew")["board_id"], owned)
        self.assertEqual(self.conn.execute("SELECT active FROM board WHERE board_id = ?", (self.old,)).fetchone()[0], 0)
        items = self.conn.execute("SELECT company_id, evidence_key FROM review_item "
                                  "WHERE kind = 'merge_candidate'").fetchall()
        self.assertEqual([tuple(i) for i in items], [(self.company, str(other))])
        event = self.conn.execute("SELECT detail FROM event WHERE kind = 'board_detached' AND entity_id = ?",
                                  (self.old,)).fetchone()
        self.assertEqual(json.loads(event[0])["why"], "same_company")
        before = dump(self.conn)
        again = reboard(self.conn, [replace(self.old)], now="2026-12-23T16:00:00Z")
        self.assertEqual([l.result for l in again.lines], ["unchanged"])
        self.assertEqual(dump(self.conn), before)

    def test_a_company_that_already_has_the_new_board_only_stops_the_old_one(self):
        kept = seed_board(self.conn, self.company, "ashby", "examplenew")
        self.conn.commit()
        report = reboard(self.conn, [replace(self.old)], now=NOW)
        self.assertEqual([(l.result, l.note) for l in report.lines],
                         [("replaced", "the company already had the new board")])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM board WHERE company_id = ? AND active = 1",
                                           (self.company,)).fetchone()[0], 1)
        self.assertEqual(self.board("ashby", "examplenew")["board_id"], kept)

    def test_a_note_records_what_a_check_by_hand_found_and_changes_nothing_else(self):
        # Dec 22: the 133 left on the check-by-hand list. Each note shows on the board's Needs-you item.
        path = write_csv(f'{self.old},note,,,,"The company\'s own site still links this address."\n')
        (row,) = read_rows(path)
        self.assertEqual((row.action, row.evidence), ("note", "The company's own site still links this address."))
        before = {t: rows for t, rows in dump(self.conn).items() if t != "event"}
        report = reboard(self.conn, [row], now=NOW)
        self.assertEqual([(l.result, l.old) for l in report.lines], [("noted", "ashby:examplegone")])
        self.assertEqual({t: rows for t, rows in dump(self.conn).items() if t != "event"}, before)
        event = self.conn.execute("SELECT actor, detail FROM event WHERE kind = 'checked_by_hand' AND entity_id = ?",
                                  (self.old,)).fetchone()
        self.assertEqual((event["actor"], json.loads(event["detail"])["text"]),
                         ("claude", "The company's own site still links this address."))
        everything = dump(self.conn)
        again = reboard(self.conn, [row], now="2026-12-23T16:00:00Z")
        self.assertEqual([l.result for l in again.lines], ["unchanged"])
        self.assertEqual(dump(self.conn), everything)

    def test_an_unknown_board_fails_its_line_only(self):
        report = reboard(self.conn, [detach(999_999), detach(self.old)], now=NOW)
        self.assertEqual([l.result for l in report.lines], ["failed", "detached"])
        self.assertEqual(report.to_json()["status"], "failed")


class CliTests(unittest.TestCase):
    def test_reboard_dry_run_then_run_on_a_scratch_store(self):
        folder = Path(tempfile.mkdtemp(prefix="reboard-cli-"))
        db = folder / "store.db"
        with mock.patch.dict(os.environ, {"OUTREACH_DB": str(db)}):
            install(db)
            conn = connect(db)
            company = seed_company(conn, "Examplegone")
            old = dead_board(conn, company)
            conn.commit()
            conn.close()
            path = write_csv(f"{old},replace,https://jobs.ashbyhq.com/examplenew,https://example.test/careers,,"
                             "Linked from the careers page\n")
            for argv, active in ((["reboard", "--csv", str(path), "--dry-run"], 1),
                                 (["reboard", "--csv", str(path)], 0)):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(cli.main(argv), 0)
                payload = json.loads(out.getvalue())
                self.assertEqual(payload["counts"], {"replaced": 1})
                conn = connect(db)
                self.assertEqual(conn.execute("SELECT active FROM board WHERE board_id = ?", (old,)).fetchone()[0],
                                 active)
                conn.close()


if __name__ == "__main__":
    unittest.main()
