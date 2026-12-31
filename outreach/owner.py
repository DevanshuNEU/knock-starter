"""Who this copy of Knock belongs to, and the check that keeps drafts from being written before that is filled in.

The owner's own words live in a few files: `owner/owner.toml`, `owner/voice/`, `owner/banned_phrases.txt`,
`mail/me.md`, the sending config and the signature. As shipped they hold the mark `FILL_IN`. While one of them still
does, `unfilled` names it and nothing drafts: the voice pack and the evidence refuse to load, the nightly drafters
stop before any model call, and every stored draft gets a block, so it can be neither approved nor sent.

`OUTREACH_OWNER` points at another owner.toml (tests use `tests/fixtures/owner.toml`).
"""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

__all__ = ["MARK", "Owner", "OwnerNotSet", "bare_link", "fill", "load_owner", "not_set_line", "unfilled"]

MARK = "FILL_IN"
_REPO = Path(__file__).resolve().parents[1]
OWNER_FILE = _REPO / "owner" / "owner.toml"
_KEYS = ("name", "link", "about")


class OwnerNotSet(Exception):
    """This copy still holds placeholders, so nothing may be drafted. The message names them."""


@dataclass(frozen=True)
class Owner:
    name: str   # as it signs an email
    link: str   # the one link every signature carries: a site or a LinkedIn profile, as a full URL
    about: str  # what they do and want, in a few words: "a project manager looking for a full-time role"


def owner_path() -> Path:
    return Path(os.environ.get("OUTREACH_OWNER") or OWNER_FILE)


def load_owner(path: Path | str | None = None) -> Owner:
    """The owner's details. A missing or broken file, or an empty value, reads as the mark: never as somebody."""
    try:
        data = tomllib.loads(Path(path if path is not None else owner_path()).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        data = {}
    values = {}
    for key in _KEYS:
        value = data.get(key)
        values[key] = value.strip() if isinstance(value, str) and value.strip() else f"{MARK}: {key}"
    return Owner(**values)


def bare_link(url: str) -> str:
    """A link without `https://`, `www.` and the last slash, in small letters, so two spellings compare equal."""
    return re.sub(r"^https?://", "", url.strip(), flags=re.I).removeprefix("www.").rstrip("/").lower()


def _marked(path: Path) -> bool:
    try:
        return MARK in path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False  # a missing file is refused by whoever reads it


def unfilled() -> list[str]:
    """Every place that still holds a placeholder, in plain words; [] when this copy is ready to draft."""
    from outreach.drafting.brief import me_path, stories_path
    from outreach.drafting.signature import signature_path
    from outreach.drafting.voice import voice_paths
    from outreach.drafts.checks import banned_path
    from outreach.sending import config as send_config

    out = [f"{owner_path()} ({key})" for key, value in vars(load_owner()).items() if MARK in value]
    files = [me_path(), *voice_paths(), stories_path(), banned_path(), signature_path(), Path(send_config.DEFAULT_PATH)]
    return out + [str(path) for path in files if _marked(path)]


def not_set_line() -> str:
    """One line naming what is still a placeholder, or "" when nothing is."""
    missing = unfilled()
    return f"this copy still holds {MARK} placeholders: {'; '.join(missing)}. Nothing was drafted." if missing else ""


def fill(text: str) -> str:
    """A prompt with the owner's name and work put in. Raises `OwnerNotSet` while either is a placeholder."""
    owner = load_owner()
    if MARK in owner.name or MARK in owner.about:
        raise OwnerNotSet(f"{owner_path()} still holds {MARK} placeholders. Nothing was drafted.")
    return text.replace("{{OWNER_NAME}}", owner.name).replace("{{OWNER_ABOUT}}", owner.about)
