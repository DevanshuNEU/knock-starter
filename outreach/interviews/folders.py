"""The vault's mock interview folders, one `MockCompany` per company folder (#349).

A folder counts when it has `brief.md` or at least one session file (`sessions/YYYY-MM-DD-N.md`). `general` is the
shared prep, not a company, and a linked folder is another name for a folder already read, so both are skipped. A
missing root is no companies, not an error: the vault may be absent on a test machine.
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from outreach.importer.read_notes import read_interview_prep

__all__ = ["MockCompany", "read_mock_companies", "interview_root", "outcomes_path", "CONFIG_PATH"]

CONFIG_PATH = Path(__file__).with_name("config.toml")
ENV = "OUTREACH_INTERVIEW_DIR"
OUTCOMES_ENV = "OUTREACH_INTERVIEW_OUTCOMES"
SKIPPED = frozenset({"general"})


@dataclass(frozen=True)
class MockCompany:
    slug: str  # the folder's name
    name: str  # the brief's `company:` when it differs from the folder name, else the folder name
    newest: str | None  # the newest session date, or None


def interview_root() -> Path:
    """`OUTREACH_INTERVIEW_DIR`, else the config's `companies`."""
    if os.environ.get(ENV):
        return Path(os.environ[ENV]).expanduser()
    data = tomllib.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    return Path(data["interviews"]["companies"]).expanduser()


def outcomes_path() -> Path:
    """His interview outcomes file: `OUTREACH_INTERVIEW_OUTCOMES`, else the config's `outcomes`."""
    if os.environ.get(OUTCOMES_ENV):
        return Path(os.environ[OUTCOMES_ENV]).expanduser()
    data = tomllib.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    return Path(data["interviews"]["outcomes"]).expanduser()


def read_mock_companies(root: Path) -> list[MockCompany]:
    root = Path(root)
    if not root.is_dir():
        return []
    out: list[MockCompany] = []
    for record in read_interview_prep(root):
        raw = record.raw
        slug = raw["slug"]
        if slug in SKIPPED or (root / slug).is_symlink():
            continue
        if not raw["has_brief"] and not raw["session_dates"]:
            continue
        brief = raw["brief"] or {}
        named = brief.get("company") if isinstance(brief.get("company"), str) else None
        name = named.strip() if named and named.strip() else slug
        dates = raw["session_dates"]
        out.append(MockCompany(slug, name, dates[-1] if dates else None))
    return out
