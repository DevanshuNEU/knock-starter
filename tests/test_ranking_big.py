"""Big companies first (2026-12-21, his ranking rule: big companies hire through a steady process; then E-Verify or
H-1B history; small companies stay only with more than 10 people, ranked below big ones).

No size hides a company any more. A company is big when it is on his big employer list (`big_employer`), has a size
on record over `[hide] size_over`, is on the giants list (`giants.toml`, unless he set its size by hand at or under
300), or has no size on file and more open roles than `[hide] likely_large_open_roles` or more software H-1B filings
in one fiscal year than `[hide] likely_large_lca_software`. The `big` signal ranks every big company above every
company that is not; `sponsor_history` orders the rest of the way. The size gate of 2026-10-27, which hid all of these,
is gone: these tests used to prove the hide and now prove the opposite."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from outreach.h1b import lookup as h1b_lookup
from outreach.plan.build import build_plan
from outreach.plan.config import default_plan_config
from outreach.ranking.big import big_why
from outreach.ranking.config import CONFIG_PATH, default_ranker_config, load_ranker_config
from outreach.ranking.giants import Giant, default_giants, load_giants
from outreach.ranking.scores import hidden_list, ranked_list
from outreach.store.timefmt import utcnow
from outreach.store.writes import add_alias, name_key
from tests import ranking_store as rs
from tests.test_ranking_job import TODAY, Base

CFG = default_ranker_config()
PLAN = default_plan_config()
ROLES = CFG.hide["likely_large_open_roles"]
LCA = CFG.hide["likely_large_lca_software"]
FRESH_SEEN = "2026-10-22T06:00:00Z"  # 2 a.m. in New York on TODAY: fresh at the plan's 08:00 moment


def lca(fy: int, software: int) -> str:
    return json.dumps({"fy": fy, "software": software, "jr": 0, "level1": 0, "newemp_jr": 0})


class GiantsListTests(unittest.TestCase):
    def test_the_shipped_list_names_the_big_companies(self):
        giants = default_giants()
        want = {"Twitch": "Amazon", "Whole Foods Market": "Amazon", "YouTube": "Alphabet",
                "GLG": "Gerson Lehrman Group",
                "ALTEN Technology USA": "ALTEN", "Intel": "", "Relativity Space": "", "Jain Global": ""}
        for name, parent in want.items():
            with self.subTest(name=name):
                got = giants.match([name_key(name)])
                self.assertIsNotNone(got, name)
                self.assertEqual(got.parent, parent)

    def test_case_punctuation_and_a_legal_suffix_do_not_matter_but_a_longer_name_does(self):
        giants = default_giants()
        for spelling in ("Twitch, Inc.", "TWITCH", "twitch llc"):
            with self.subTest(spelling=spelling):
                self.assertEqual(giants.match([name_key(spelling)]).name, "Twitch")
        self.assertIsNone(giants.match([name_key("Lucid Computing"), name_key("Twitch Labs Startup")]))
        self.assertIsNone(giants.match([]))

    def test_the_reason_names_the_parent(self):
        self.assertEqual(Giant("Twitch", "Amazon").reason(), "Part of Amazon (giants list)")
        self.assertEqual(Giant("Intel", "").reason(), "Intel is on the giants list")
        self.assertEqual(Giant("Amazon", "Amazon").reason(), "Amazon is on the giants list")

    def test_a_bad_file_fails_loudly(self):
        bad = {
            "a name twice": ('[[group]]\nparent = "A"\nnames = ["Twitch"]\n'
                             '[[group]]\nparent = "B"\nnames = ["twitch, inc."]\n'),
            "no parent": '[[group]]\nnames = ["Twitch"]\n',
            "no names": '[[group]]\nparent = "Amazon"\nnames = []\n',
            "a name with no key": '[[group]]\nparent = "Amazon"\nnames = ["!!"]\n',
            "an unknown field": '[[group]]\nparent = "Amazon"\nnames = ["Twitch"]\nsize = 1000\n',
            "an unknown table": '[giants]\nnames = ["Twitch"]\n',
        }
        for case, text in bad.items():
            with self.subTest(case=case), tempfile.TemporaryDirectory() as d:
                p = Path(d) / "giants.toml"
                p.write_text(text, encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_giants(p)


class BigWhyTests(unittest.TestCase):
    """The pure rule the loader and the signal share."""

    def why(self, **kw):
        base = dict(size_low=None, size_high=None, size_confidence=None, size_locked=False, giant=None, band=None,
                    open_roles=0, lca_software=0, hide=CFG.hide)
        base.update(kw)
        return big_why(**base)

    def test_each_way_to_be_big_and_its_reason(self):
        self.assertIsNone(self.why())
        self.assertEqual(self.why(band=10000).reason, "On the big employer list, 10,000+ people")
        self.assertEqual(self.why(band=1000).reason, "On the big employer list, 1,000 to 10,000 people")
        self.assertEqual(self.why(size_low=1200, size_confidence="estimate").reason,
                         "Over 300 people: 1,200 (estimate)")
        self.assertEqual(self.why(size_low=201, size_high=500, size_confidence="estimate").kind, "size")
        self.assertIsNone(self.why(size_low=50, size_high=300, size_confidence="confirmed"))
        self.assertEqual(self.why(giant=Giant("Twitch", "Amazon")).reason, "Part of Amazon (giants list)")
        self.assertEqual(self.why(open_roles=412).reason, "Likely big, size not on file: 412 open roles")
        self.assertEqual(self.why(lca_software=LCA + 1).reason,
                         f"Likely big, size not on file: {LCA + 1} software H-1B filings in one fiscal year")

    def test_the_bars_are_strict_and_a_known_size_beats_the_likely_signs(self):
        self.assertIsNone(self.why(open_roles=ROLES, lca_software=LCA))
        self.assertIsNone(self.why(size_low=50, size_high=100, size_confidence="estimate", open_roles=ROLES + 50))

    def test_a_size_he_set_by_hand_beats_the_giants_list_but_an_estimate_does_not(self):
        twitch = Giant("Twitch", "Amazon")
        self.assertIsNone(self.why(giant=twitch, size_low=250, size_high=300, size_confidence="estimate",
                                   size_locked=True))
        self.assertEqual(self.why(giant=twitch, size_low=50, size_high=50, size_confidence="estimate").kind, "giant")


class ConfigTests(unittest.TestCase):
    def config_with(self, old: str, new: str):
        text = CONFIG_PATH.read_text(encoding="utf-8")
        self.assertIn(old, text)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.toml"
            p.write_text(text.replace(old, new), encoding="utf-8")
            return load_ranker_config(p)

    def test_the_shipped_thresholds(self):
        self.assertEqual((ROLES, LCA, CFG.hide["tiny_at_most"]), (100, 100, 10))

    def test_a_threshold_below_25_or_not_whole_is_refused(self):
        for key in ("likely_large_open_roles", "likely_large_lca_software"):
            for bad in ("24", "0", "100.5", "true"):
                with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                    self.config_with(f"{key} = 100", f"{key} = {bad}")
            with self.subTest(key=key, missing=True), self.assertRaises(KeyError):
                self.config_with(f"{key} = 100\n", "")


class BigFirstTests(Base):
    def new_grad(self, name: str, *, roles: int = 1) -> int:
        cid, board = self.company(name)
        self.role(cid, board)
        for _ in range(roles - 1):
            rs.posting(self.conn, cid, "Account Executive", board_id=board, posted_on="2026-10-17")
        return cid

    def listed(self, cid: int, band: int = 10000) -> None:
        now = utcnow()
        self.conn.execute("INSERT INTO big_employer(company_id, headcount_low, careers_system, careers_url, "
                          "added_at, updated_at) VALUES (?, ?, 'Greenhouse', 'https://example.com/careers', ?, ?)",
                          (cid, band, now, now))

    def scored(self) -> dict:
        return {s.company_id: s for s in self.rank().scored}

    def order(self) -> list[int]:
        return [s.company_id for s in ranked_list(self.conn)]

    def test_giants_and_a_size_over_300_are_no_longer_hidden_and_rank_first(self):
        twitch, intel, small = self.new_grad("Twitch"), self.new_grad("Intel"), self.new_grad("Small Labs")
        known = self.new_grad("Known Big")
        rs.evidence(self.conn, known, "size", value="5000", num_low=5000, num_high=5000, confidence="confirmed")
        rs.evidence(self.conn, small, "size", value="40", num_low=40, num_high=40, confidence="confirmed")
        got = self.scored()
        for cid in (twitch, intel, known, small):
            self.assertIsNone(got[cid].hide)
        self.assertEqual(got[twitch].values["big"].reason, "Part of Amazon (giants list)")
        self.assertEqual(got[intel].values["big"].reason, "Intel is on the giants list")
        self.assertEqual(got[known].values["big"].reason, "Over 300 people: 5,000 (confirmed)")
        self.assertEqual(got[small].values["big"].value, 0.0)
        self.assertEqual(self.order()[-1], small)
        self.assertEqual(hidden_list(self.conn), [])

    def test_a_big_company_with_weaker_everything_ranks_above_a_small_one_with_everything(self):
        big, cid_small = self.new_grad("Plain Big Co"), None
        self.listed(big, 1000)
        cid_small, board = self.company("Everything Small")
        self.role(cid_small, board, final=True, sponsorship="yes")
        rs.evidence(self.conn, cid_small, "size", value="20", num_low=20, num_high=20, confidence="confirmed")
        self.ev(cid_small, "everify", "enrolled")
        self.ev(cid_small, "lca", lca(2025, 5))
        self.ev(cid_small, "cap_exempt", "confirmed")
        self.ev(big, "everify", "not_enrolled")
        got = self.scored()
        self.assertEqual(got[big].values["big"].reason, "On the big employer list, 1,000 to 10,000 people")
        self.assertGreater(got[big].score, got[cid_small].score)
        self.assertEqual(self.order(), [big, cid_small])

    def test_among_big_companies_e_verify_or_h1b_history_comes_first(self):
        plain, everify, h1b, lca_co = (self.new_grad(n) for n in ("Plain Big", "Verify Big", "Visa Big", "Lca Big"))
        for cid in (plain, everify, h1b, lca_co):
            self.listed(cid)
        # Give the plain one every other edge it can have.
        board = self.conn.execute("SELECT board_id FROM board WHERE company_id = ?", (plain,)).fetchone()[0]
        self.role(plain, board, "Software Engineer I", final=True, sponsorship="yes")
        self.ev(plain, "cap_exempt", "confirmed")
        self.ev(everify, "everify", "enrolled")
        self.ev(lca_co, "lca", lca(2025, 3))
        with tempfile.TemporaryDirectory() as d:
            Path(d, "companies.md").write_text(
                "# H-1B approvals by company\n\n| Company | FY2025 | Trend | USCIS name |\n| --- | --- | --- | --- |\n"
                "| Visa Big | 40 | steady | VISA BIG INC |\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"OUTREACH_H1B_DIR": d}):
                h1b_lookup.forget()
                self.addCleanup(h1b_lookup.forget)
                got = self.scored()
        self.assertEqual(got[h1b].values["sponsor_history"].reason,
                         "Sponsor history: 40 H-1B approvals on the H-1B list")
        self.assertEqual(got[everify].values["sponsor_history"].reason, "Sponsor history: E-Verify enrolled")
        self.assertEqual(got[lca_co].values["sponsor_history"].reason,
                         "Sponsor history: software H-1B filings (LCA) on record")
        self.assertEqual(got[plain].values["sponsor_history"].reason, "No E-Verify, H-1B or LCA record")
        order = self.order()
        self.assertEqual(order[-1], plain)
        self.assertEqual(set(order[:3]), {everify, h1b, lca_co})

    def test_no_h1b_list_built_is_unknown_and_adds_nothing(self):
        cid = self.new_grad("Visa Big")
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"OUTREACH_H1B_DIR": d}):
            h1b_lookup.forget()
            self.addCleanup(h1b_lookup.forget)
            got = self.scored()
        self.assertEqual(got[cid].values["sponsor_history"].value, 0.0)

    def test_a_giant_matches_through_a_name_alias_and_a_merged_duplicate(self):
        alias_co = self.new_grad("TI Holdco")
        add_alias(self.conn, alias_co, "Twitch Interactive, Inc.", "legal_name")
        add_alias(self.conn, alias_co, "Twitch", "dba")
        survivor = self.new_grad("Chipmaker Labs")
        dup = self.new_grad("Intel Corp")
        rs.merge(self.conn, dup, survivor)
        board_only = self.new_grad("Board Name Co")
        add_alias(self.conn, board_only, "greenhouse:twitch", "ats")  # a board key is not a name
        got = self.scored()
        self.assertIn("Amazon", got[alias_co].values["big"].reason)
        self.assertIn("Intel", got[survivor].values["big"].reason)
        self.assertEqual(got[board_only].values["big"].value, 0.0)

    def test_the_big_list_counts_through_a_merged_duplicate(self):
        survivor, dup = self.new_grad("Survivor Co"), self.new_grad("Old Name Co")
        self.listed(dup, 300)
        rs.merge(self.conn, dup, survivor)
        self.assertEqual(self.scored()[survivor].values["big"].reason, "On the big employer list, 300 to 1,000 people")

    def test_a_store_without_the_big_employer_table_still_ranks(self):
        giant, plain = self.new_grad("Intel"), self.new_grad("Plain Co")
        self.conn.execute("DROP TABLE big_employer")
        got = self.scored()
        self.assertEqual(got[giant].values["big"].reason, "Intel is on the giants list")
        self.assertEqual(got[plain].values["big"].value, 0.0)

    def test_open_roles_or_lca_filings_over_the_bar_make_an_unknown_size_big(self):
        at, over = self.new_grad("At Edge", roles=ROLES), self.new_grad("Over Edge", roles=ROLES + 1)
        lca_at, lca_over = self.new_grad("At Lca"), self.new_grad("Over Lca")
        self.ev(lca_at, "lca", lca(2025, LCA))
        self.ev(lca_over, "lca", lca(2024, LCA + 1))
        got = self.scored()
        self.assertEqual(got[at].values["big"].value, 0.0)
        self.assertEqual(got[over].values["big"].reason, f"Likely big, size not on file: {ROLES + 1} open roles")
        self.assertEqual(got[lca_at].values["big"].value, 0.0)
        self.assertEqual(got[lca_over].values["big"].value, 1.0)
        self.assertTrue(all(s.hide is None for s in got.values()))

    def test_ten_or_fewer_people_hide_as_tiny_on_the_no_go_page_and_write_nothing(self):
        tiny, eleven = self.new_grad("Two Person Shop"), self.new_grad("Eleven Co")
        rs.evidence(self.conn, tiny, "size", value="2-10", num_low=2, num_high=10, confidence="estimate")
        rs.evidence(self.conn, eleven, "size", value="11", num_low=11, num_high=11, confidence="estimate")
        before = self.all_rows("company")
        run = self.rank()
        self.assertEqual(run.hidden, {"no_go": 0, "tiny": 1})
        hidden = {s.company_id: s.signals["hide"] for s in hidden_list(self.conn)}
        self.assertEqual(set(hidden), {tiny})
        self.assertEqual(hidden[tiny]["kind"], "tiny")
        self.assertTrue(hidden[tiny]["reason"].startswith("10 or fewer people: 2 to 10 (estimate evidence"))
        self.assertEqual(self.order(), [eleven])
        self.assertEqual(self.all_rows("company"), before)
        self.assertEqual(self.all_rows("no_go"), [])


class PicksTests(Base):
    """Through the real ranker into the plan: big companies are picks again, first."""

    def fresh_new_grad(self, name: str, *, roles: int = 1) -> int:
        cid, board = self.company(name)
        pid = rs.posting(self.conn, cid, board_id=board, posted_on=TODAY.isoformat(), first_seen_at=FRESH_SEEN,
                         last_seen_at=FRESH_SEEN)
        rs.decision(self.conn, pid)
        for _ in range(roles - 1):
            rs.posting(self.conn, cid, "Account Executive", board_id=board, posted_on="2026-10-17")
        return cid

    def test_giants_and_probably_big_companies_are_picked_again(self):
        names = {"Twitch": 1, "Intel": 1, "Many Roles": ROLES + 1, "Small Labs": 1, "Small Robotics": 1}
        ids = {n: self.fresh_new_grad(n, roles=k) for n, k in names.items()}
        self.rank()
        names_of = {v: k for k, v in ids.items()}
        order = [names_of[s.company_id] for s in ranked_list(self.conn)]
        self.assertEqual(set(order[:3]), {"Twitch", "Intel", "Many Roles"}, "big companies rank first")
        self.assertEqual(set(order[3:]), {"Small Labs", "Small Robotics"})
        picked = build_plan(self.conn, today=TODAY, read_boards=False, dry_run=True).chosen
        self.assertTrue({"Twitch", "Intel"} <= {names_of[r.company_id] for r in picked})


if __name__ == "__main__":
    unittest.main()
