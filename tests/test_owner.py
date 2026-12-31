"""This copy ships with placeholders, nothing that sends or drafts switched on, and a refusal to draft while a
placeholder is left (outreach/owner.py). The model and the store are never reached before the refusal."""
import os
import re
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

import outreach.first_drafter.run as first
import outreach.followup_drafter.run as followup
from outreach import owner
from outreach.deploy.jobs import ALL_JOBS, OFF
from outreach.drafting.brief import read_evidence
from outreach.drafting.signature import read_signature
from outreach.drafting.voice import VoiceUnreadable, load_voice_pack
from outreach.first_drafter.config import load_drafter_config as first_config
from outreach.followup_drafter.config import load_drafter_config as followup_config
from tests.test_mcp_drafts import DraftCase
from tests.test_mcp_save_note import NoteCase

ROOT = Path(__file__).resolve().parent.parent
SHIPPED = ("owner/owner.toml", "owner/voice/how-i-write.md", "owner/voice/my-rules.md", "owner/voice/outreach-voice.md",
           "owner/voice/stories.md", "mail/me.md", "outreach/sending/config.toml")
NOW = "2026-11-18T10:00:00Z"


def shipped_owner():
    """The owner file as shipped, or a stand-in with its placeholders once the owner has filled theirs in."""
    path = Path(tempfile.mkdtemp(prefix="outreach-owner-test-")) / "owner.toml"
    path.write_text(f'name = "{owner.MARK}: your name"\nlink = "https://a.example"\nabout = "a tester"\n', encoding="utf-8")
    return mock.patch.dict(os.environ, {"OUTREACH_OWNER": str(path)})


class ShippedStateTest(unittest.TestCase):
    """What the copy ships with. These stop holding as the owner fills things in, so they look only while the owner
    file still has its first placeholder."""

    def setUp(self):
        if owner.MARK not in (ROOT / "owner" / "owner.toml").read_text(encoding="utf-8"):
            self.skipTest("this copy has an owner now")

    def test_every_owner_file_ships_with_a_placeholder(self):
        for name in SHIPPED:
            self.assertIn(owner.MARK, (ROOT / name).read_text(encoding="utf-8"), name)

    def test_no_account_sends_and_no_drafter_is_on(self):
        sending = tomllib.loads((ROOT / "outreach/sending/config.toml").read_text(encoding="utf-8"))
        self.assertEqual([a["sends"] for a in sending["account"]], [False])
        for name in ("first_drafter", "followup_drafter"):
            cfg = tomllib.loads((ROOT / "outreach" / name / "config.toml").read_text(encoding="utf-8"))
            self.assertIs(cfg["drafter"]["enabled"], False, name)

    def test_the_sender_and_the_drafters_are_not_installed(self):
        for job in ("sender", "first-drafter", "followup-drafter", "judge", "job-alerts"):
            self.assertIn(f"com.knock.outreach-{job}", OFF)

    def test_an_unfilled_copy_names_every_file(self):
        real = {"OUTREACH_OWNER": str(ROOT / "owner/owner.toml"), "OUTREACH_VOICE_DIR": str(ROOT / "owner/voice"),
                "OUTREACH_STORIES": str(ROOT / "owner/voice/stories.md"), "OUTREACH_MAIL_HOME": str(ROOT / "mail")}
        with mock.patch.dict(os.environ, real), \
                mock.patch("outreach.sending.config.DEFAULT_PATH", ROOT / "outreach/sending/config.toml"):
            said = "\n".join(owner.unfilled())
        for name in SHIPPED:
            self.assertIn(name, said)


class OffListTest(unittest.TestCase):
    def test_every_label_in_off_is_a_real_job(self):
        self.assertLessEqual(OFF, {job.label for job in ALL_JOBS})


class RefusalTest(unittest.TestCase):
    def test_the_filled_in_test_owner_is_ready(self):
        self.assertEqual(owner.unfilled(), [])
        self.assertEqual(owner.not_set_line(), "")

    def test_a_missing_or_broken_owner_file_is_nobody(self):
        for text in (None, "not toml [", 'name = ""\n'):
            path = Path(tempfile.mkdtemp(prefix="outreach-owner-test-")) / "owner.toml"
            if text is not None:
                path.write_text(text, encoding="utf-8")
            got = owner.load_owner(path)
            self.assertTrue(all(owner.MARK in v for v in (got.name, got.link, got.about)), text)

    def test_voice_and_evidence_refuse_to_load(self):
        with shipped_owner():
            for load in (load_voice_pack, read_evidence):
                with self.assertRaisesRegex(VoiceUnreadable, owner.MARK):
                    load()

    def test_a_prompt_cannot_be_filled(self):
        with shipped_owner(), self.assertRaises(owner.OwnerNotSet):
            owner.fill("You write for {{OWNER_NAME}}.")

    def test_the_drafters_stop_before_any_call_or_store_read(self):
        for module, cfg in ((first, first_config()), (followup, followup_config())):
            model = mock.Mock(side_effect=AssertionError("the model was called"))
            with shipped_owner():
                got = module.run_drafter(model, cfg, now=NOW, path="/nowhere/none.db")
            self.assertEqual(got.status, "failed", module.__name__)
            self.assertIn(owner.MARK, got.reason)
            model.assert_not_called()

    def test_a_placeholder_in_the_signature_file_counts(self):
        path = Path(tempfile.mkdtemp(prefix="outreach-owner-test-")) / "signature.txt"
        path.write_text("FILL_IN: name\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"OUTREACH_SIGNATURE": str(path)}):
            self.assertEqual(owner.unfilled(), [str(path)])

    def test_the_signature_is_the_owners_own(self):
        me = owner.load_owner()
        self.assertEqual(read_signature(Path("/nowhere/signature.txt")), f"{me.name}\n{me.link}")


class EmailToolsRefuseTest(DraftCase):
    def test_the_brief_is_refused_and_a_saved_email_is_blocked(self):
        ready = self.draft_args()
        with shipped_owner():
            got = self.error("draft_brief", {"person_id": ready["person_id"]})
            self.assertIn(owner.MARK, got["message"] + got["fix"])
            self.error("save_draft", ready)
        self.assertEqual(self.db.execute("SELECT count(*) FROM message").fetchone()[0], 0)


class NoteToolRefusesTest(NoteCase):
    def test_a_linkedin_note_is_refused(self):
        with shipped_owner():
            self.error("save_linkedin_note", self.args())
        self.assertIsNone(self.draft())


if __name__ == "__main__":
    unittest.main()
