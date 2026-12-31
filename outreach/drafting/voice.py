"""The voice pack: his voice files, read by code so the model never decides whether to read them (#135).

`OUTREACH_VOICE_DIR` overrides the folder (tests point it at `tests/fixtures/voice`); the default is
`~/Knock/owner/voice`. A missing, unreadable or empty file raises `VoiceUnreadable`: nothing is drafted from a pack
that is not whole.
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

__all__ = ["OWNER_VOICE", "VOICE_FILES", "require_owner", "voice_paths", "VoicePack", "VoiceUnreadable", "load_voice_pack"]

OWNER_VOICE = Path(__file__).resolve().parents[2] / "owner" / "voice"
VOICE_FILES = ("how-i-write.md", "my-rules.md", "outreach-voice.md")


class VoiceUnreadable(Exception):
    """A voice file could not be read, or is empty. `path` names it."""

    def __init__(self, path: Path | str, why: str = "cannot be read"):
        super().__init__(f"{path} {why}")
        self.path = str(path)


@dataclass(frozen=True)
class VoicePack:
    files: tuple[tuple[str, str], ...]  # (path relative to the owner folder, text), in VOICE_FILES order
    digest: str                         # sha256 hex over every path and text, so any edit changes it


def _root(root: Path | str | None = None) -> Path:
    return Path(root or os.environ.get("OUTREACH_VOICE_DIR") or OWNER_VOICE).expanduser()


def voice_paths() -> list[Path]:
    return [_root() / rel for rel in VOICE_FILES]


def require_owner() -> None:
    """Raises `VoiceUnreadable` while this copy still holds a placeholder (`outreach.owner`): no brief, no draft."""
    from outreach.owner import MARK, unfilled

    missing = unfilled()
    if missing:
        raise VoiceUnreadable("; ".join(missing), f"still holds a {MARK} placeholder")


def load_voice_pack(root: Path | str | None = None) -> VoicePack:
    if root is None:
        require_owner()
    base = _root(root)
    files, sha = [], hashlib.sha256()
    for rel in VOICE_FILES:
        try:
            text = (base / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            raise VoiceUnreadable(base / rel) from None
        if not text.strip():
            raise VoiceUnreadable(base / rel, "is empty")
        files.append((rel, text))
        sha.update(rel.encode() + b"\0" + text.encode() + b"\0")
    return VoicePack(tuple(files), sha.hexdigest())
