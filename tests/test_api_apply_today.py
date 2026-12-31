"""Apply today on `GET /api/jobs/apply-today` (job plan step 4): Today's ranked list of fitting jobs from the last 48
hours, camelCase on the wire, and a posting marked applied through the job list's own write leaves it. Scratch store,
reads only but for that write, no network."""
import os
import tempfile
from pathlib import Path
from unittest import mock

from outreach.h1b import lookup
from tests.ranking_store import decision, evidence, posting
from tests.storetest import seed_company
from tests.test_api_jobs import JobsCase

# NOW is 2026-11-10 15:14 UTC, 10:14 in New York.
RECENT = "2026-11-10T09:00:00Z"
OLD = "2026-11-08T09:00:00Z"  # more than 48 hours before NOW


class ApplyTodayApiCase(JobsCase):
    def setUp(self):
        super().setUp()
        d = Path(tempfile.mkdtemp(prefix="outreach-h1b-apply-api-"))
        patch = mock.patch.dict(os.environ, {"OUTREACH_H1B_DIR": str(d)})
        patch.start()
        self.addCleanup(patch.stop)
        lookup.forget()
        self.addCleanup(lookup.forget)

    def at(self, company, when, title="Software Engineer"):
        pid = posting(self.conn, company, title, first_seen_at=when, last_seen_at=when, list_at=when)
        decision(self.conn, pid, level_tier="new_grad", level_ok=1)
        return pid

    def view(self):
        res = self.get("/api/jobs/apply-today")
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()


class ApplyTodayApiTest(ApplyTodayApiCase):
    def test_the_view_is_camel_case_ranked_and_counts_today_against_five(self):
        big = seed_company(self.conn, "Bigco")
        evidence(self.conn, big, "size", num_low=8000, num_high=8000)
        small = self.company("Smallco", size=40)
        s = self.at(small, RECENT, "Backend Engineer")
        b = self.at(big, "2026-11-09T20:00:00Z")
        self.at(small, OLD)
        body = self.view()
        self.assertEqual(sorted(body), ["appliedToday", "asOf", "h1bKnown", "rows", "target"])
        self.assertEqual((body["asOf"], body["appliedToday"], body["target"], body["h1bKnown"]),
                         (self.now, 0, 5, False))
        self.assertEqual([r["postingId"] for r in body["rows"]], [b, s])
        row = body["rows"][0]
        self.assertEqual(sorted(row), ["companyId", "companyName", "everify", "fact", "freehireSeenAt", "listAt", "postingId", "rank",
                                       "timeKind", "title", "url"])
        self.assertIsNone(row["everify"])
        self.assertIsNone(row["freehireSeenAt"])
        self.assertEqual((row["companyName"], row["rank"], row["fact"], row["listAt"], row["timeKind"]),
                         ("Bigco", "big", "Big company, 8,000 people", "2026-11-09T20:00:00Z", "found"))
        self.assertEqual((body["rows"][1]["rank"], body["rows"][1]["fact"]), ("other", "40 people"))

    def test_marking_applied_takes_the_row_off_and_counts_it(self):
        co = self.company("Smallco", size=40)
        a, b = self.at(co, RECENT, "Role A"), self.at(co, RECENT, "Role B")
        self.assertEqual(self.view()["appliedToday"], 0)
        res = self.post(f"/api/jobs/{a}/applied", {})
        self.assertEqual(res.status_code, 200, res.text)
        body = self.view()
        self.assertEqual(([r["postingId"] for r in body["rows"]], body["appliedToday"]), ([b], 1))

    def test_nothing_new_is_an_empty_list_not_an_error(self):
        self.at(self.company(size=40), OLD)
        body = self.view()
        self.assertEqual((body["rows"], body["appliedToday"]), ([], 0))


class EVerifyAnswerApiTest(ApplyTodayApiCase):
    """His answer after Check E-Verify: `POST /api/companies/{companyId}/everify` (job plan step 7)."""

    def answer(self, company_id, value, **kw):
        return self.post(f"/api/companies/{company_id}/everify", {"value": value}, **kw)

    def test_his_answer_is_stored_once_and_re_ranks_the_row(self):
        plain, checked = self.company("Plainco", size=40), self.company("Checkco", size=40)
        p = self.at(plain, RECENT)
        c = self.at(checked, "2026-11-10T08:00:00Z")
        self.assertEqual([r["postingId"] for r in self.view()["rows"]], [p, c])
        res = self.answer(checked, "enrolled")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json(), {"companyId": checked, "value": "enrolled", "stored": True})
        rows = self.view()["rows"]
        self.assertEqual([(r["postingId"], r["rank"], r["fact"], r["everify"]) for r in rows],
                         [(c, "everify", "E-Verify enrolled", "enrolled"), (p, "other", "40 people", None)])
        again = self.answer(checked, "enrolled")
        self.assertEqual(again.json()["stored"], False)
        self.assertEqual(self.conn.execute("SELECT count(*), max(locked), max(source_kind) FROM evidence "
                                           "WHERE company_id = ? AND fact = 'everify'", (checked,)).fetchone()[:],
                         (1, 1, "hand"))

    def test_an_unknown_company_or_value_writes_nothing(self):
        self.assertEqual(self.answer(999, "enrolled").status_code, 404)
        co = self.company("Acme", size=40)
        self.assertIn(self.answer(co, "maybe").status_code, (400, 422))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM evidence WHERE fact = 'everify'").fetchone()[0], 0)
