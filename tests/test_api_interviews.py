"""Interviewing on the API (#349): `GET /api/interviews` and his two answers. Scratch store and scratch folders."""
import os
from unittest import mock

from tests.apitest import NOW, ApiCase
from tests.interviewseed import mock_root, staffed


class InterviewsApiTest(ApiCase):
    def setUp(self):
        super().setUp()
        self.root = mock_root(("corvia", None), ("northwind", None))
        patch = mock.patch.dict(os.environ, {"OUTREACH_INTERVIEW_DIR": str(self.root)})
        patch.start()
        self.addCleanup(patch.stop)
        self.corvia = staffed(self.conn, "Corvia")

    def status(self, cid):
        return self.conn.execute("SELECT status, close_reason FROM company WHERE company_id = ?", (cid,)).fetchone()

    def test_the_question_is_listed(self):
        res = self.get("/api/interviews")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json(), {"questions": [
            {"folder": "corvia", "step": "interviewing", "text": "Interviewing at Corvia?",
             "choices": [{"companyId": self.corvia, "name": "Corvia", "detail": "1 person, not emailed yet"}]}]})

    def test_reading_writes_nothing(self):
        before = self.conn.total_changes
        self.get("/api/interviews")
        self.assertEqual(self.conn.total_changes, before)
        self.assertEqual(tuple(self.status(self.corvia)), ("working", None))

    def test_yes_closes_then_details_are_asked_and_saved(self):
        res = self.post("/api/interviews/answer", {"folder": "corvia", "companyId": self.corvia})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json(), {"closed": ["Corvia"]})
        self.assertEqual(tuple(self.status(self.corvia)), ("closed", "interview"))
        [q] = self.get("/api/interviews").json()["questions"]
        self.assertEqual((q["step"], q["text"]), ("details", "Interviewing at Corvia"))
        res = self.post("/api/interviews/details", {"folder": "corvia", "round": "Onsite", "nextOn": "2026-12-20"})
        self.assertEqual(res.status_code, 200, res.text)
        row = self.conn.execute("SELECT round, next_on, details_at FROM interview_answer").fetchone()
        self.assertEqual(tuple(row), ("Onsite", "2026-12-20", NOW))
        self.assertEqual(self.get("/api/interviews").json(), {"questions": []})

        expected = {"company": "Corvia", "closed_at": NOW, "round": "Onsite", "next_on": "2026-12-20"}
        self.assertEqual(self.get("/api/summary").json()["interviewing"]["companies"], [expected])
        self.assertEqual(self.get("/api/interviews/details").json()[0]["round"], "Onsite")

    def test_prep_metadata_only(self):
        folder = self.root / "corvia"
        (folder / "notes.md").write_text("private")
        (folder / "linked").symlink_to(self.root)
        (folder / "alias").symlink_to(folder / "notes.md")
        files = self.get("/api/interviews/prep/corvia").json()
        self.assertIn("notes.md", [f["name"] for f in files])
        self.assertTrue(all(set(f) == {"name", "modifiedAt"} and "link" not in f["name"]
                            and f["name"] != "alias" for f in files))
        (self.root / "alias").symlink_to(folder)
        self.assertEqual(self.get("/api/interviews/prep/alias").status_code, 404)

    def test_skip_details(self):
        self.post("/api/interviews/answer", {"folder": "corvia", "companyId": self.corvia})
        res = self.post("/api/interviews/details", {"folder": "corvia", "skip": True})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.get("/api/interviews").json(), {"questions": []})

    def test_no_is_remembered_and_has_no_follow_up(self):
        res = self.post("/api/interviews/answer", {"folder": "corvia", "companyId": None})
        self.assertEqual(res.json(), {"closed": []})
        self.assertEqual(tuple(self.status(self.corvia)), ("working", None))
        self.assertEqual(self.get("/api/interviews").json(), {"questions": []})
        res = self.post("/api/interviews/details", {"folder": "corvia", "round": "Onsite"})
        self.assertEqual((res.status_code, res.json()["code"]), (409, "not_allowed"))

    def test_answering_twice_is_refused(self):
        self.post("/api/interviews/answer", {"folder": "corvia", "companyId": None})
        res = self.post("/api/interviews/answer", {"folder": "corvia", "companyId": self.corvia})
        self.assertEqual((res.status_code, res.json()["code"]), (409, "not_allowed"))
        self.assertEqual(tuple(self.status(self.corvia)), ("working", None))

    def test_a_bad_date_is_bad_request(self):
        self.post("/api/interviews/answer", {"folder": "corvia", "companyId": self.corvia})
        res = self.post("/api/interviews/details", {"folder": "corvia", "round": "", "nextOn": "soon"})
        self.assertEqual((res.status_code, res.json()["code"]), (400, "bad_request"))

    def test_company_id_is_required_even_when_null(self):
        res = self.post("/api/interviews/answer", {"folder": "corvia"})
        self.assertEqual(res.status_code, 400, res.text)

    def test_add_date_after_skip_without_replacing_a_date(self):
        self.test_skip_details()
        body = {"folder": "corvia", "nextOn": "2026-12-20"}
        self.assertEqual(self.post("/api/interviews/details", body).status_code, 200)
        self.assertNotEqual(self.post("/api/interviews/details", dict(body, nextOn="2026-12-21")).status_code, 200)
        self.assertEqual(self.get("/api/interviews/details").json()[0]["nextOn"], body["nextOn"])

    def test_add_date_for_a_company_already_closed_as_interview(self):
        # Closed as Interviewing on Done, never answered: its one matching prep folder takes the date.
        from tests import apiseed as seed
        cid = seed.company(self.conn, "Northwind", "closed", close_reason="interview")
        seed.person(self.conn, cid, "Contact")
        res = self.post("/api/interviews/details", {"folder": "northwind", "nextOn": "2026-12-20"})
        self.assertEqual(res.status_code, 200, res.text)
        saved, = [d for d in self.get("/api/interviews/details").json() if d["folder"] == "northwind"]
        self.assertEqual((saved["companyId"], saved["nextOn"]), (cid, "2026-12-20"))
