"""The big employer list import (2026-12-21): `python -m outreach.sources import-big --csv PATH [--dry-run]`.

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
from outreach.sources.big_list import BigRow, board_for, import_big, read_rows, site_boards
from outreach.store import connect
from outreach.install import install
from tests.storetest import fresh_store, seed_board, seed_company

HEADER = "company,category,careers system,board URL,headcount band (estimate),H-1B approvals,status detail\n"
TABLES = ("company", "board", "big_employer", "evidence", "event", "review_item", "company_alias", "company_name_key")


def write_csv(text: str, header: str = HEADER) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="big-list-test-"))
    path = folder / "big.csv"
    path.write_text(header + text, encoding="utf-8")
    return path


def row(name, system="Greenhouse", url="https://job-boards.greenhouse.io/examplebig", band="10,000+", site=None):
    return BigRow(name=name, careers_system=system, board_url=url, band=band, site_url=site)


def dump(conn) -> dict:
    """Every row of the tables an import may touch, to prove a run changed nothing."""
    return {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1")] for t in TABLES}


class ReadRowsTests(unittest.TestCase):
    def test_columns_in_any_order_extras_ignored_and_a_blank_url_is_none(self):
        path = write_csv('Examplebig Cloud,Public software,Workday wd5,https://examplebig.wd5.myworkdayjobs.com/External,'
                         '"1,000 to 10,000",120,x\nExamplebig Retail,Retail,not identified,,"300 to 1,000",5,y\n')
        a, b = read_rows(path)
        self.assertEqual((a.name, a.careers_system, a.board_url, a.headcount_low),
                         ("Examplebig Cloud", "Workday wd5", "https://examplebig.wd5.myworkdayjobs.com/External", 1000))
        self.assertEqual((b.board_url, b.headcount_low, b.site_url), (None, 300, None))

    def test_a_careers_site_column_is_read(self):
        path = write_csv('Examplebig Net,Workday wd5,https://examplebig.wd5.myworkdayjobs.com/Ext,"10,000+",'
                         'https://careers.examplebig.net/sitemap.xml\n',
                         header="company,careers system,board URL,headcount band,careers site\n")
        (r,) = read_rows(path)
        self.assertEqual((r.headcount_low, r.site_url), (10000, "https://careers.examplebig.net/sitemap.xml"))

    def test_a_bad_band_names_its_line_and_a_missing_column_is_refused(self):
        with self.assertRaisesRegex(ValueError, "line 3"):
            read_rows(write_csv('A Co,x,Greenhouse,https://job-boards.greenhouse.io/aco,"10,000+",1,z\n'
                                'B Co,x,Greenhouse,https://job-boards.greenhouse.io/bco,huge,1,z\n'))
        with self.assertRaisesRegex(ValueError, "missing column"):
            read_rows(write_csv("A Co,Greenhouse\n", header="company,careers system\n"))


class BoardForTests(unittest.TestCase):
    def ref(self, system, url):
        r = board_for(row("Examplebig", system, url))
        return (r.ats, r.token) if r else None

    def test_the_reader_families(self):
        cases = {
            ("Greenhouse", "https://job-boards.greenhouse.io/examplebig"): ("greenhouse", "examplebig"),
            ("Lever", "https://jobs.lever.co/examplebig"): ("lever", "examplebig"),
            ("Ashby", "https://jobs.ashbyhq.com/Examplebig.ai"): ("ashby", "examplebig.ai"),
            ("Workday wd1", "https://examplebig.wd1.myworkdayjobs.com/en-US/External_Careers"):
                ("workday", "examplebig.wd1/External_Careers"),
            ("Oracle Recruiting", "https://abcd.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1"):
                ("oracle_orc", "abcd.fa.us2.oraclecloud.com/CX_1"),
            ("Eightfold", "https://explore.jobs.netflix.net/careers"): ("eightfold", "netflix"),
            ("Eightfold", "https://examplebig.eightfold.ai/careers"): ("eightfold", "examplebig"),
            ("iCIMS (Jibe)", "https://careers.examplebig.com/jobs"): ("icims", "careers.examplebig.com"),
            ("Gem", "https://jobs.gem.com/examplebig"): ("gem", "examplebig"),
            ("SmartRecruiters", "https://careers.smartrecruiters.com/Examplebig"): ("smartrecruiters", "examplebig"),
        }
        for (system, url), want in cases.items():
            self.assertEqual(self.ref(system, url), want, system)

    def test_no_board_for_a_system_knock_cannot_read_a_part_of_or_a_mismatch(self):
        self.assertIsNone(self.ref("own site", "https://careers.examplebig.com"))
        self.assertIsNone(self.ref("Phenom", "https://careers.examplebig.com/us/en"))
        self.assertIsNone(self.ref("part of Examplebig Parent (Workday wd12)", "https://p.wd12.myworkdayjobs.com/P"))
        self.assertIsNone(self.ref("Workday wd5", "https://job-boards.greenhouse.io/examplebig"))
        self.assertIsNone(board_for(BigRow("Examplebig", "Greenhouse", None, "10,000+")))


class SiteBoardsTests(unittest.TestCase):
    """#7B: the boards the once-a-day readers read, from a line."""

    def boards(self, system, url, site=None):
        return [(b.ats, b.token) for b in site_boards(row("Examplebig", system, url, site=site))]

    def test_a_careers_site_and_a_jobvite_page(self):
        self.assertEqual(self.boards("Phenom", "https://careers.examplebig.com/us/en"),
                         [("careers_site", "careers.examplebig.com")])
        self.assertEqual(self.boards("Radancy (TalentBrew)", "https://jobs.examplebig.com/"),
                         [("careers_site", "jobs.examplebig.com")])
        self.assertEqual(self.boards("Workday wd5", "https://examplebig.wd5.myworkdayjobs.com/Ext",
                                     site="https://Careers.Examplebig.net/sitemap.xml"),
                         [("careers_site", "careers.examplebig.net")])
        self.assertEqual(self.boards("Jobvite", "https://jobs.jobvite.com/ExampleBig/jobs"),
                         [("jobvite", "examplebig")])

    def test_none_for_an_own_site_a_part_of_or_a_family_knock_reads(self):
        self.assertEqual(self.boards("own site", "https://careers.examplebig.com"), [])
        self.assertEqual(self.boards("part of Examplebig Parent (Phenom)", "https://careers.parent.com"), [])
        self.assertEqual(self.boards("Greenhouse", "https://job-boards.greenhouse.io/examplebig"), [])
        self.assertEqual(self.boards("Jobvite", None), [])


class ImportTests(unittest.TestCase):
    NOW = "2026-12-21T22:00:00Z"

    def setUp(self):
        self.conn = fresh_store()
        self.addCleanup(self.conn.close)

    def run_import(self, rows, **kw):
        return import_big(self.conn, rows, now=self.NOW, **kw)

    def big_row(self, cid):
        return self.conn.execute("SELECT * FROM big_employer WHERE company_id = ?", (cid,)).fetchone()

    def test_a_new_company_gets_its_row_its_board_its_band_and_a_size_estimate(self):
        (line,) = self.run_import([row("Examplebig Cloud", band="1,000 to 10,000")]).lines
        self.assertEqual((line.company, line.board, line.row, line.size), ("created", "added", "added", "added"))
        cid = line.company_id
        self.assertEqual(self.conn.execute("SELECT name, status FROM company WHERE company_id = ?", (cid,)).fetchone()[:],
                         ("Examplebig Cloud", "candidate"))
        b = self.conn.execute("SELECT ats, token, found_by, active FROM board WHERE company_id = ?", (cid,)).fetchone()
        self.assertEqual(tuple(b), ("greenhouse", "examplebig", "import", 1))
        r = self.big_row(cid)
        self.assertEqual((r["headcount_low"], r["careers_system"], r["careers_url"]),
                         (1000, "Greenhouse", "https://job-boards.greenhouse.io/examplebig"))
        size = self.conn.execute("SELECT value, num_low, num_high, confidence, source_kind FROM evidence "
                                 "WHERE company_id = ? AND fact = 'size'", (cid,)).fetchone()
        self.assertEqual(tuple(size), ("1000-10000", 1000, 10000, "estimate", "other"))

    def test_a_company_with_no_reader_still_gets_its_row_and_link(self):
        (line,) = self.run_import([row("Examplebig Social", "own site", "https://www.examplebig-social.com/jobs")]).lines
        self.assertEqual((line.company, line.board, line.row), ("created", "none", "added"))
        self.assertEqual(self.big_row(line.company_id)["careers_url"], "https://www.examplebig-social.com/jobs")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM board").fetchone()[0], 0)

    def test_a_phenom_line_gets_a_careers_site_board_and_a_second_run_changes_nothing(self):
        line_row = row("Examplebig Chips", "Phenom", "https://careers.examplebig-chips.com/us/en")
        (line,) = self.run_import([line_row]).lines
        self.assertEqual((line.board, line.site), ("none", "added"))
        b = self.conn.execute("SELECT ats, token, found_by FROM board WHERE company_id = ?",
                              (line.company_id,)).fetchone()
        self.assertEqual(tuple(b), ("careers_site", "careers.examplebig-chips.com", "import"))
        before = dump(self.conn)
        (again,) = self.run_import([line_row]).lines
        self.assertEqual(again.site, "exists")
        self.assertEqual(dump(self.conn), before)

    def test_a_known_company_is_found_by_name_and_a_known_board_by_its_board(self):
        by_name = seed_company(self.conn, "Examplebig Systems, Inc.")
        by_board = seed_company(self.conn, "Some Other Name")
        seed_board(self.conn, by_board, ats="lever", token="examplebigdata")
        lines = self.run_import([row("Examplebig Systems"),
                                 row("Examplebig Data", "Lever", "https://jobs.lever.co/examplebigdata")]).lines
        self.assertEqual([(l.company_id, l.company, l.board) for l in lines],
                         [(by_name, "matched_name", "added"), (by_board, "matched_board", "exists")])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM company").fetchone()[0], 2)

    def test_a_board_stored_with_other_case_is_the_same_board_and_gets_no_second_row(self):
        holder = seed_company(self.conn, "Examplebig Radio")
        seed_board(self.conn, holder, ats="workday", token="examplebigradio.wd5/Careers")
        (line,) = self.run_import([row("Examplebig Radio Solutions", "Workday wd5",
                                       "https://examplebigradio.wd5.myworkdayjobs.com/careers")]).lines
        self.assertEqual((line.company_id, line.company, line.board), (holder, "matched_board", "exists"))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM board").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM company").fetchone()[0], 1)

    def test_existing_size_evidence_is_kept(self):
        cid = seed_company(self.conn, "Examplebig Sized")
        self.conn.execute("INSERT INTO evidence(company_id, fact, value, num_low, num_high, confidence, source_kind, "
                          "recorded_at) VALUES (?, 'size', '5001-10000', 5001, 10000, 'estimate', 'linkedin', ?)",
                          (cid, self.NOW))
        (line,) = self.run_import([row("Examplebig Sized")]).lines
        self.assertEqual(line.size, "kept")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM evidence WHERE company_id = ? AND fact = 'size'",
                                           (cid,)).fetchone()[0], 1)

    def test_a_removed_company_is_left_alone(self):
        cid = seed_company(self.conn, "Examplebig Gone")
        self.conn.execute("UPDATE company SET status = 'removed', remove_reason = 'not a fit' WHERE company_id = ?",
                          (cid,))
        before = dump(self.conn)
        (line,) = self.run_import([row("Examplebig Gone")]).lines
        self.assertEqual((line.company, line.company_id, line.board, line.row), ("removed", cid, "skipped", "skipped"))
        self.assertEqual(dump(self.conn)["company"], before["company"])
        self.assertIsNone(self.big_row(cid))

    def test_two_live_companies_with_the_name_use_the_one_with_boards_and_raise_one_merge_item(self):
        bare = seed_company(self.conn, "Examplebig AI")
        with_board = seed_company(self.conn, "examplebig ai")
        seed_board(self.conn, with_board, ats="ashby", token="examplebig-ai-old")
        (line,) = self.run_import([row("Examplebig AI", "Workday wd5", "https://examplebigai.wd5.myworkdayjobs.com/X")]).lines
        self.assertEqual((line.company, line.company_id), ("ambiguous", with_board))
        self.assertIn(f"#{bare}", line.note)
        items = self.conn.execute("SELECT count(*) FROM review_item WHERE kind = 'merge_candidate'").fetchone()[0]
        self.assertEqual(items, 1)
        self.run_import([row("Examplebig AI", "Workday wd5", "https://examplebigai.wd5.myworkdayjobs.com/X")])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM review_item WHERE kind = 'merge_candidate'")
                         .fetchone()[0], 1)

    def test_a_board_another_company_holds_is_never_moved(self):
        holder = seed_company(self.conn, "Holder Co")
        seed_board(self.conn, holder, ats="greenhouse", token="examplebig")
        mine = seed_company(self.conn, "Examplebig Mine")
        self.conn.execute("INSERT INTO source(source_name, version) VALUES ('big_list', 'big-list-1')")
        self.conn.execute("INSERT INTO company_source(company_id, source_name, source_ref, first_seen_at, last_seen_at) "
                          "VALUES (?, 'big_list', 'big_list:examplebigmine', ?, ?)", (mine, self.NOW, self.NOW))
        (line,) = self.run_import([row("Examplebig Mine")]).lines
        self.assertEqual((line.company_id, line.company, line.board), (mine, "matched_before", "conflict"))
        self.assertIn("another company holds", line.note)
        owner = self.conn.execute("SELECT company_id FROM board WHERE token = 'examplebig'").fetchone()[0]
        self.assertEqual(owner, holder)

    def test_a_second_run_changes_nothing_and_finds_every_company_it_linked(self):
        rows = [row("Examplebig Cloud"), row("Examplebig Social", "own site", "https://www.examplebig-social.com/jobs"),
                row("Examplebig Retail", "not identified", None, band="300 to 1,000")]
        self.run_import(rows)
        before = dump(self.conn)
        again = self.run_import(rows)
        self.assertEqual(dump(self.conn), before)
        self.assertEqual({l.company for l in again.lines}, {"matched_before"})
        self.assertEqual({l.row for l in again.lines}, {"same"})
        self.assertEqual({l.board for l in again.lines}, {"exists", "none"})

    def test_a_changed_line_brings_the_row_up_to_date(self):
        self.run_import([row("Examplebig Cloud", band="300 to 1,000")])
        (line,) = self.run_import([row("Examplebig Cloud", band="10,000+")]).lines
        self.assertEqual(line.row, "updated")
        self.assertEqual(self.big_row(line.company_id)["headcount_low"], 10000)

    def test_a_dry_run_keeps_nothing_and_counts_what_the_real_run_does(self):
        seed_company(self.conn, "Examplebig Systems")
        rows = [row("Examplebig Systems"), row("Examplebig Cloud", "Lever", "https://jobs.lever.co/examplebigcloud"),
                row("Examplebig Social", "own site", "https://www.examplebig-social.com/jobs")]
        before = dump(self.conn)
        dry = self.run_import(rows, dry_run=True)
        self.assertEqual(dump(self.conn), before)
        self.assertFalse(self.conn.in_transaction)
        real = self.run_import(rows)
        self.assertEqual(dry.counts(), real.counts())
        self.assertEqual((dry.to_json()["dry_run"], real.to_json()["dry_run"]), (True, False))


class CliTests(unittest.TestCase):
    def test_import_big_through_main_dry_run_then_real(self):
        db = Path(tempfile.mkdtemp(prefix="big-list-cli-")) / "outreach.db"
        install(str(db))
        path = write_csv('Examplebig Cloud,x,Greenhouse,https://job-boards.greenhouse.io/examplebig,"10,000+",1,z\n')
        with mock.patch.dict(os.environ, {"OUTREACH_DB": str(db)}):
            for args, kept in ((["--dry-run"], 0), ([], 1)):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    code = cli.main(["import-big", "--csv", str(path), *args])
                payload = json.loads(out.getvalue())
                self.assertEqual((code, payload["status"], payload["lines"]), (0, "ok", 1))
                self.assertEqual(payload["company"], {"created": 1})
                conn = connect(str(db))
                self.assertEqual(conn.execute("SELECT count(*) FROM big_employer").fetchone()[0], kept)
                conn.close()


if __name__ == "__main__":
    unittest.main()
