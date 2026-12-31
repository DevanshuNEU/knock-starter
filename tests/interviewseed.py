"""Shared seeds for the Interviewing tests (#349): mock folders on disk and companies with people."""
import tempfile
from pathlib import Path

from tests import apiseed as seed


def mock_root(*folders: tuple[str, str | None]) -> Path:
    """A temp vault folder with one mock folder per (slug, brief company name or None), each with one session."""
    root = Path(tempfile.mkdtemp(prefix="interviews-test-"))
    for slug, name in folders:
        sub = root / slug
        (sub / "sessions").mkdir(parents=True)
        (sub / "sessions" / "2026-12-11-1.md").write_text("notes\n", encoding="utf-8")
        if name is not None:
            (sub / "brief.md").write_text(f"---\ncompany: {name}\n---\n", encoding="utf-8")
    return root


def staffed(conn, name: str, status: str = "working", people: int = 1, **cols) -> int:
    """A company with `people` people on it."""
    cid = seed.company(conn, name, status=status, **cols)
    for n in range(people):
        seed.person(conn, cid, name=f"Contact {n + 1}")
    return cid
