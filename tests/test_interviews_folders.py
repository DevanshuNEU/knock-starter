"""Reading the vault's mock interview folders (#349): one `MockCompany` per folder that has a brief or a session."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from outreach.interviews.folders import MockCompany, interview_root, read_mock_companies


def _folder(root: Path, slug: str, *, brief: str | None = None, sessions: tuple[str, ...] = ()) -> Path:
    sub = root / slug
    sub.mkdir(parents=True)
    if brief is not None:
        (sub / "brief.md").write_text(brief, encoding="utf-8")
    if sessions:
        (sub / "sessions").mkdir()
        for name in sessions:
            (sub / "sessions" / name).write_text("notes\n", encoding="utf-8")
    return sub


class FoldersTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="interviews-test-"))

    def test_folder_with_session_counts(self):
        _folder(self.root, "corvia", sessions=("2026-12-11-1.md", "2026-12-14-1.md"))
        self.assertEqual(read_mock_companies(self.root), [MockCompany("corvia", "corvia", "2026-12-14")])

    def test_folder_with_only_brief_counts(self):
        _folder(self.root, "hyperion", brief="---\ncompany: hyperion\n---\n")
        self.assertEqual(read_mock_companies(self.root), [MockCompany("hyperion", "hyperion", None)])

    def test_folder_with_neither_does_not_count(self):
        sub = _folder(self.root, "empty")
        (sub / "notes.md").write_text("x", encoding="utf-8")
        self.assertEqual(read_mock_companies(self.root), [])

    def test_general_and_symlinks_are_skipped(self):
        _folder(self.root, "general", brief="---\ncompany: general\n---\n")
        _folder(self.root, "acmeai", brief="---\ncompany: acmeai\n---\n")
        os.symlink(self.root / "acmeai", self.root / "acme-ai")
        self.assertEqual([m.slug for m in read_mock_companies(self.root)], ["acmeai"])

    def test_display_name_from_brief(self):
        _folder(self.root, "retold-ai", brief="---\ncompany: Retold AI\n---\n")
        _folder(self.root, "cheldon", brief="---\ncompany: Cheldon\n---\n")
        _folder(self.root, "distell-ai", brief="# no front matter\n")
        self.assertEqual([(m.slug, m.name) for m in read_mock_companies(self.root)],
                         [("cheldon", "Cheldon"), ("distell-ai", "distell-ai"), ("retold-ai", "Retold AI")])

    def test_missing_root_is_empty(self):
        self.assertEqual(read_mock_companies(self.root / "nope"), [])

    def test_root_from_env_then_config(self):
        with mock.patch.dict(os.environ, {"OUTREACH_INTERVIEW_DIR": str(self.root)}):
            self.assertEqual(interview_root(), self.root)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("OUTREACH_INTERVIEW_DIR", None)
            self.assertEqual(interview_root(),
                             Path("~/Knock/owner/interview-prep/companies").expanduser())


if __name__ == "__main__":
    unittest.main()
