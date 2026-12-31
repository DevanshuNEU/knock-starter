import dataclasses
import json
import os
import shutil
import tempfile
import uuid
from datetime import date
from pathlib import Path
from unittest import mock

from outreach.plan.drafts import get_draft_by_id, save_linkedin_draft
from outreach.plan.prepare_store import store_company_result
from outreach.plan.prepare_targets import Target
from tests.test_api_plan import BANNED, CFG, DAY, FIX, UNCONFIRMED, PlanCase
from tests.test_plan_notecheck import OWN_BODY, OWN_FACTS, OWN_REASON

DASH = chr(0x2014)


class PlanWriteCase(PlanCase):
    def setUp(self):
        super().setUp()
        self.settings = dataclasses.replace(self.settings, banned_phrases=FIX / "banned_phrases.txt")
        self.build()
        home = Path(tempfile.mkdtemp(prefix="outreach-plan-writes-"))
        self.addCleanup(shutil.rmtree, home, True)
        shutil.copy(FIX / "me.md", home / "me.md")
        patcher = mock.patch.dict(os.environ, {"OUTREACH_MAIL_HOME": str(home)})
        patcher.start()
        self.addCleanup(patcher.stop)

    # ------------------------------------------------------------------------------------------- calls

    def save_note(self, note_id: int, text: str, reason_line: str, revision: int, key: str | None = None):
        return self.client.put(f"/api/notes/{note_id}",
                               content=json.dumps({"text": text, "reasonLine": reason_line, "revision": revision}),
                               headers={"Content-Type": "application/json", "Idempotency-Key": key or str(uuid.uuid4())})

    def confirm(self, note_id: int, revision: int):
        return self.post(f"/api/notes/{note_id}/confirm", {"revision": revision})

    def refused(self, res, code: str, status: int) -> dict:
        self.assertEqual((res.status_code, res.json()["code"]), (status, code), res.text)
        return res.json()

    # ------------------------------------------------------------------------------------------- reads

class NoteTests(PlanWriteCase):
    def test_save_note_goes_through_save_linkedin_draft_and_its_checks(self):
        note = self.lena_note
        text = ("Hi Lena, I read your post on the queue rewrite " + DASH + " real synergy there. "
                + "I built a similar job runner and would like to hear how the team works. " * 4)
        self.assertGreater(len(text), 300)
        got = self.ok(self.save_note(note.draft_id, text, note.reason_line, note.revision))
        self.assertEqual((got["noteId"], got["text"], got["chars"], got["maxChars"]),
                         (note.draft_id, text, len(text), 300))
        blocks = {c["code"] for c in got["checks"] if c["severity"] == "block"}
        self.assertTrue({"note_too_long", "banned_phrase", "dash"} <= blocks, blocks)
        self.assertEqual((got["savedBy"], got["revision"]), ("owner", note.revision + 1))
        stored = get_draft_by_id(self.conn, note.draft_id)
        self.assertEqual((stored.saved_by, stored.body), ("owner", text))
        self.assertEqual(got["checks"], [c.to_json() for c in stored.checks])

    def test_changing_the_reason_line_makes_it_written(self):
        note = self.jonah_note
        same = self.ok(self.save_note(note.draft_id, note.body + " Thanks.", note.reason_line, note.revision))
        # his note is his reason (#9, 2026-10-26): the line stays Claude's proposal, but nothing asks him to confirm it
        self.assertEqual((same["reasonState"], same["needsYourLine"], same["savedBy"]), ("proposed", False, "owner"))
        line = "Your talk on step functions"
        got = self.ok(self.save_note(note.draft_id, f"Hi Jonah, {line} was great.", line, same["revision"]))
        self.assertEqual((got["reasonState"], got["needsYourLine"], got["reasonLine"]), ("written", False, line))

    def test_confirm_route_confirms_and_refuses_an_empty_line(self):
        note = self.jonah_note
        got = self.ok(self.confirm(note.draft_id, note.revision))
        self.assertEqual((got["reasonState"], got["needsYourLine"], got["savedBy"], got["revision"]),
                         ("confirmed", False, "owner", note.revision + 1))
        self.assertEqual(get_draft_by_id(self.conn, note.draft_id).reason_state, "confirmed")
        empty = save_linkedin_draft(self.conn, person_id=self.people["Turso"], body="Hi Ines, a short note.",
                                    reason_line="", facts=[], saved_by="claude", cfg=CFG, banned=BANNED,
                                    unconfirmed=UNCONFIRMED)
        self.refused(self.confirm(empty.draft_id, empty.revision), "bad_request", 400)
        self.assertEqual(get_draft_by_id(self.conn, empty.draft_id).reason_state, "proposed")

    def test_save_note_stale_revision_conflicts(self):
        note = self.lena_note
        self.refused(self.save_note(note.draft_id, "Hi Lena, new words.", note.reason_line, note.revision + 5),
                     "conflict", 409)
        self.refused(self.confirm(note.draft_id, note.revision + 5), "conflict", 409)
        self.assertEqual(get_draft_by_id(self.conn, note.draft_id).body, note.body)

    def test_an_unknown_note_is_not_found_and_a_blank_note_is_a_bad_request(self):
        self.refused(self.save_note(999999, "Hi.", "", 1), "not_found", 404)
        self.refused(self.confirm(999999, 1), "not_found", 404)
        note = self.lena_note
        self.refused(self.save_note(note.draft_id, "   ", note.reason_line, note.revision), "bad_request", 400)

    def night_note(self):
        """A night prepare draft with a reason line and a fact about Claude's text, as the owner's own note was."""
        return save_linkedin_draft(self.conn, person_id=self.people["Turso"], body=f"Hi Ines, {OWN_REASON}",
                                   reason_line=OWN_REASON, facts=OWN_FACTS, saved_by="claude", cfg=CFG,
                                   banned=BANNED, unconfirmed=UNCONFIRMED)

    def test_his_own_note_over_a_night_draft_is_not_judged_by_its_line_or_facts(self):
        night = self.night_note()
        got = self.ok(self.save_note(night.draft_id, OWN_BODY, night.reason_line, night.revision))
        self.assertEqual((got["chars"], got["maxChars"]), (297, 300))
        self.assertEqual(got["checks"], [])
        self.assertEqual((got["savedBy"], got["reasonState"], got["needsYourLine"]), ("owner", "proposed", False))
        self.assertEqual([f["inNote"] for f in got["facts"]], [False])
        # an empty line is fine for his note too
        again = self.ok(self.save_note(night.draft_id, OWN_BODY, "", got["revision"]))
        self.assertEqual((again["checks"], again["needsYourLine"]), ([], False))

    def test_his_own_note_still_blocks_on_the_limit_and_honesty(self):
        night = self.night_note()
        revision = night.revision
        for text, code in ((OWN_BODY + "abcd", "note_too_long"), (OWN_BODY[:200] + " Real synergy.", "banned_phrase"),
                           (OWN_BODY[:200] + f" Agents {DASH} infra.", "dash"),
                           (OWN_BODY[:200] + " We have a mutual connection.", "banned_phrase"),
                           (OWN_BODY[:200] + " TODO", "placeholder")):
            got = self.ok(self.save_note(night.draft_id, text, night.reason_line, revision))
            revision = got["revision"]
            blocks = [c["code"] for c in got["checks"] if c["severity"] == "block"]
            self.assertIn(code, blocks, text)
            self.assertFalse({"reason_not_in_note", "fact_not_in_note", "reason_missing"} & set(blocks), blocks)

    def test_confirming_is_not_needed_for_his_note_and_still_works(self):
        night = self.night_note()
        mine = self.ok(self.save_note(night.draft_id, OWN_BODY, night.reason_line, night.revision))
        self.assertFalse(mine["needsYourLine"])
        got = self.ok(self.confirm(night.draft_id, mine["revision"]))
        self.assertEqual((got["reasonState"], got["needsYourLine"], got["checks"]), ("confirmed", False, []))

    def test_a_replayed_save_of_his_note_writes_once(self):
        night = self.night_note()
        key = str(uuid.uuid4())
        first = self.ok(self.save_note(night.draft_id, OWN_BODY, night.reason_line, night.revision, key=key))
        again = self.ok(self.save_note(night.draft_id, OWN_BODY, night.reason_line, night.revision, key=key))
        self.assertEqual(again, first)
        self.assertEqual(get_draft_by_id(self.conn, night.draft_id).revision, night.revision + 1)
        self.refused(self.save_note(night.draft_id, OWN_BODY + " Thanks.", night.reason_line, night.revision),
                     "conflict", 409)

    def test_a_later_claude_prepare_does_not_overwrite_the_saved_note(self):
        note = self.jonah_note
        mine = self.ok(self.save_note(note.draft_id, "Hi Jonah, my own words about step functions.",
                                      note.reason_line, note.revision))
        before = tuple(self.conn.execute("SELECT * FROM linkedin_draft WHERE draft_id = ?", (note.draft_id,)).fetchone())
        target = Target(company_id=self.ids["Inngest"], name="Inngest", domain="inngest.example", lane="level_role",
                        role=None, reasons=(), post=None, known_people=())
        reply = {"company_id": self.ids["Inngest"], "none_reason": "", "candidates": [{
            "name": "Jonah Park", "title": "Software Engineer", "role_kind": "engineer", "linkedin_url": None,
            "email": None,
            "sources": [{"kind": "team", "url": "https://inngest.example/team", "label": "Team page",
                         "quote": "Jonah Park, Software Engineer at Inngest"}],
            "note": {"body": "Hi Jonah, I saw your talk and would like to hear more.", "reason_line": "I saw your talk",
                     "facts": []}}]}
        got = store_company_result(self.conn, target, reply, run_id=1, version="pv-test", today=date.fromisoformat(DAY),
                                   cfg=CFG, banned=BANNED, unconfirmed=UNCONFIRMED)
        self.assertEqual(got.drafts, 0)
        self.assertTrue(any("DraftLocked" in p for p in got.problems), got.problems)
        after = tuple(self.conn.execute("SELECT * FROM linkedin_draft WHERE draft_id = ?", (note.draft_id,)).fetchone())
        self.assertEqual(after, before)
