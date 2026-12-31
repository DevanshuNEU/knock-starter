"""Apply today (job plan step 4, 2026-12-21): the fitting jobs of the last 48 hours, big companies first, then E-Verify
or H-1B history, and how many he applied to today.

Made-up companies on a fresh store and a temp H-1B folder; nothing here reaches the network or a live path.
"""
import os
import tempfile
from pathlib import Path
from unittest import mock

from outreach.h1b import lookup
from outreach.outcomes.context import build_context
from outreach.pipeline.apply_today import HOURS, TARGET, apply_today, applied_today
from outreach.store import append_event
from outreach.store.writes import log_touch, undo_touch
from tests.ranking_store import evidence, no_go
from tests.test_pipeline_joblist import NOW, JobListCase
from tests.test_pipeline_joblist_big_seen import listed

# NOW is 2026-11-03 15:00 UTC (10:00 in New York).
H5 = "2026-11-03T10:00:00Z"  # 5 hours before NOW
H20 = "2026-11-02T19:00:00Z"
H47 = "2026-11-01T16:00:00Z"
H49 = "2026-11-01T14:00:00Z"  # outside 48 hours

H1B_FILE = """# H-1B approvals by company

| Company | FY2022 | FY2023 | FY2024 | FY2025 | FY2026 | Trend | USCIS name |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Visaco | 0 | 1 | 2 | 4 | 7 | rising | VISACO INC |
| Oneco | 0 | 0 | 0 | 0 | 1 | new | ONECO INC |
"""


class ApplyTodayCase(JobListCase):
    def setUp(self):
        super().setUp()
        self.h1b = Path(tempfile.mkdtemp(prefix="outreach-h1b-apply-"))
        patch = mock.patch.dict(os.environ, {"OUTREACH_H1B_DIR": str(self.h1b)})
        patch.start()
        self.addCleanup(patch.stop)
        lookup.forget()
        self.addCleanup(lookup.forget)

    def build_h1b(self):
        (self.h1b / "companies.md").write_text(H1B_FILE, encoding="utf-8")
        lookup.forget()

    def at(self, company, when, title="Software Engineer", **dec):
        return self.job(company, title, posted=None, seen=when, list_at=when, **dec)

    def read(self, now=NOW):
        return apply_today(self.conn, now)

    def shown(self, now=NOW):
        return [r.posting_id for r in self.read(now).rows]

    def apply(self, pid, company, at, key):
        ctx = build_context(source="own", lane="own", role_kind=None, role_age_days=None, ranker_version=None,
                            signals={}, role_named=True)
        return log_touch(self.conn, person_id=None, company_id=company, channel="application", sent_at=at,
                         context=ctx, posting_id=pid, idempotency_key=key)


class WhichPostingsTests(ApplyTodayCase):
    def test_only_the_last_48_hours_and_never_a_posting_with_no_date(self):
        co = self.company(size=40)
        recent, edge = self.at(co, H5), self.at(co, H47)
        self.at(co, H49)
        self.job(co, posted=None, seen=H5, list_at=None)  # date unknown
        self.assertEqual(HOURS, 48)
        self.assertEqual(self.shown(), [recent, edge])

    def test_only_your_level(self):
        co = self.company(size=40)
        fit = self.at(co, H5)
        self.at(co, H5, tier="swe2", ok=0, level_state="reject")
        self.at(co, H5, "Data Analyst", role="other")
        self.assertEqual(self.shown(), [fit])

    def test_a_company_of_ten_or_fewer_people_never_shows(self):
        self.at(self.company("Tinyco", size=8), H5)
        self.assertEqual(self.shown(), [])

    def test_applied_passed_no_go_closed_and_removed_never_show(self):
        keep = self.at(self.company(size=40), H5)
        applied_co = self.company(size=40)
        applied = self.at(applied_co, H5)
        self.apply(applied, applied_co, H5, "apply-today-applied-1")
        passed_co = self.company(size=40)
        passed = self.at(passed_co, H5)
        append_event(self.conn, entity="posting", entity_id=passed, company_id=passed_co, kind="posting_passed",
                     actor="owner", at=H5, detail={"posting_id": passed}, idempotency_key="apply-today-pass-1")
        nogo = self.company(size=40)
        self.at(nogo, H5)
        no_go(self.conn, nogo)
        closed = self.company(size=40)
        self.at(closed, H5)
        self.conn.execute("UPDATE company SET status = 'closed', close_reason = 'other' WHERE company_id = ?",
                          (closed,))
        removed = self.company(size=40)
        self.at(removed, H5)
        self.conn.execute("UPDATE company SET status = 'removed', remove_reason = 'hand' WHERE company_id = ?",
                          (removed,))
        self.assertEqual(self.shown(), [keep])


class OrderTests(ApplyTodayCase):
    def test_big_first_then_e_verify_or_h1b_then_the_rest_newest_first_in_each(self):
        self.build_h1b()
        small_new = self.at(self.company("Smallco", size=40), H5)
        visa = self.at(self.company("Visaco", size=60), H20)
        everify = self.at(self.company("Verifyco", size=50, everify=True), H47)
        mid = self.at(self.company("Midco", size=600), H5)
        listed_co = self.company("Listed Bigco", size=500)
        listed(self.conn, listed_co)
        on_list = self.at(listed_co, H47)
        large_old, large_new = (self.at(self.company(f"Bigco {i}", size=5000), when) for i, when in
                                ((1, "2026-11-02T08:00:00Z"), (2, H20)))
        rows = self.read().rows
        # Large companies (over 1,000 people or on the big list) first, newest first; then other big ones; then
        # E-Verify or H-1B history, newest first; then the rest.
        self.assertEqual([r.posting_id for r in rows], [large_new, large_old, on_list, mid, visa, everify, small_new])
        self.assertEqual([r.rank for r in rows], ["big", "big", "big", "big", "h1b", "everify", "other"])

    def test_each_row_says_the_one_fact_that_ranked_it(self):
        self.build_h1b()
        rows = {}
        rows["large"] = self.at(self.company("Bigco", size=12000), H5)
        rows["giant"] = self.at(self.company("Twitch"), H5)  # on the giants list, no size on file
        rows["mid"] = self.at(self.company("Midco", size=450), H5)
        rows["everify"] = self.at(self.company("Verifyco", size=50, everify=True), H5)
        rows["visa"] = self.at(self.company("Visaco", size=60), H5)
        rows["one"] = self.at(self.company("Oneco", size=60), H5)
        rows["small"] = self.at(self.company("Smallco", size=40), H5)
        rows["unknown"] = self.at(self.company("Mysteryco"), H5)
        facts = {r.posting_id: r.fact for r in self.read().rows}
        self.assertEqual({k: facts[v] for k, v in rows.items()}, {
            "large": "Big company, 12,000 people", "giant": "Big company", "mid": "Big company, 450 people",
            "everify": "E-Verify enrolled", "visa": "14 H-1B approvals", "one": "1 H-1B approval",
            "small": "40 people", "unknown": "Size not known"})

    def test_an_open_size_band_says_or_more(self):
        co = self.company("Hugeco")
        evidence(self.conn, co, "size", num_low=10000)  # "10000+": a floor, no top
        self.at(co, H5)
        self.assertEqual([r.fact for r in self.read().rows], ["Big company, 10,000 or more people"])

    def test_each_time_says_what_it_is(self):
        co = self.company(size=40)
        board_time = self.job(co, "A", posted=None, seen="2026-11-03T10:30:00Z", posted_at=H5, list_at=H5)
        board_day = self.job(co, "B", posted=None, seen="2026-11-03T10:30:00Z", list_at="2026-11-03T05:00:00Z")
        found = self.at(co, H20, "C")
        kinds = {r.posting_id: r.time_kind for r in self.read().rows}
        self.assertEqual(kinds, {board_time: "posted", board_day: "date", found: "found"})

    def test_a_company_guessed_big_says_its_size_is_not_known(self):
        co = self.company("Manyroles")
        for i in range(51):
            self.at(co, H5, f"Engineer {i}", us="yes")
        rows = self.read().rows
        self.assertEqual({(r.rank, r.fact) for r in rows}, {("big", "Big company, size not known")})

    def test_without_an_h1b_list_nothing_ranks_on_h1b_and_it_says_so(self):
        visa = self.at(self.company("Visaco", size=60), H20)
        small = self.at(self.company("Smallco", size=40), H5)
        out = self.read()
        self.assertFalse(out.h1b_known)
        self.assertEqual([r.posting_id for r in out.rows], [small, visa])
        self.build_h1b()
        out = self.read()
        self.assertTrue(out.h1b_known)
        self.assertEqual([r.posting_id for r in out.rows], [visa, small])


class AppliedTodayTests(ApplyTodayCase):
    def test_counts_postings_applied_to_today_in_new_york_against_five(self):
        co = self.company(size=40)
        a, b, c, d = (self.at(co, H47, f"Role {i}") for i in range(4))
        self.apply(a, co, "2026-11-03T13:00:00Z", "apply-today-count-a")  # 08:00 today in New York
        self.apply(b, co, "2026-11-03T14:30:00Z", "apply-today-count-b")
        self.apply(b, co, "2026-11-03T14:40:00Z", "apply-today-count-b2")  # the same posting twice counts once
        self.apply(c, co, "2026-11-03T03:00:00Z", "apply-today-count-c")  # 22:00 yesterday in New York
        undone = self.apply(d, co, "2026-11-03T14:00:00Z", "apply-today-count-d")
        undo_touch(self.conn, undone, at="2026-11-03T14:05:00Z", revision=1)
        self.assertEqual(applied_today(self.conn, NOW), 2)
        out = self.read()
        self.assertEqual((out.applied_today, out.target, TARGET), (2, 5, 5))
