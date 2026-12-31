"""The giants list: companies known to be big, each under its parent (2026-10-27; read by the `big` signal since
2026-12-21, his ranking rule: big companies first).

`giants.toml` holds the names; this module loads them into `Giants`, keyed by `outreach.store.writes.name_key`, so a
company matches whatever case, punctuation or legal suffix its stored name has. `giants_by_company` asks
`Giants.match` with every name key a company is known by, and the `big` signal ranks a match first. The list hides
nothing. A bad file fails loudly: a missing parent or names, a name with no key, an unknown field, or a name listed
twice.
"""
from __future__ import annotations

import functools
import sqlite3
import tomllib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from outreach.store.writes import NAME_ALIAS_SOURCES, name_key

__all__ = ["GIANTS_PATH", "Giant", "Giants", "load_giants", "default_giants", "giants_by_company"]

GIANTS_PATH = Path(__file__).with_name("giants.toml")
_FIELDS = {"parent", "names"}


@dataclass(frozen=True)
class Giant:
    name: str    # as the list writes it
    parent: str  # "" when the company is large on its own

    def reason(self) -> str:
        """The `big` signal's reason: "Part of Amazon (giants list)" or "Intel is on the giants list"."""
        if self.parent and name_key(self.parent) != name_key(self.name):
            return f"Part of {self.parent} (giants list)"
        return f"{self.name} is on the giants list"


@dataclass(frozen=True)
class Giants:
    by_key: Mapping[str, Giant]

    def match(self, keys: Iterable[str]) -> Giant | None:
        """The giant any of these name keys is, else None. Keys are tried in sorted order, so the answer is stable."""
        for key in sorted(set(keys)):
            if key in self.by_key:
                return self.by_key[key]
        return None


def load_giants(path: Path = GIANTS_PATH) -> Giants:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    unknown = set(data) - {"group"}
    if unknown:
        raise ValueError(f"{Path(path).name}: unknown table {sorted(unknown)}; only [[group]] is read")
    by_key: dict[str, Giant] = {}
    for i, group in enumerate(data.get("group", []), 1):
        extra = set(group) - _FIELDS
        if extra:
            raise ValueError(f"{Path(path).name}: group {i} has unknown fields {sorted(extra)}")
        parent, names = group.get("parent"), group.get("names")
        if not isinstance(parent, str):
            raise ValueError(f"{Path(path).name}: group {i} needs a parent (\"\" for a company large on its own)")
        if not isinstance(names, list) or not names:
            raise ValueError(f"{Path(path).name}: group {i} ({parent or 'no parent'}) needs a list of names")
        for name in names:
            key = name_key(name) if isinstance(name, str) else ""
            if not key:
                raise ValueError(f"{Path(path).name}: group {i} has a name with no letters or digits: {name!r}")
            if key in by_key:
                raise ValueError(f"{Path(path).name}: {name!r} is listed twice (key {key!r}, "
                                 f"first as {by_key[key].name!r})")
            by_key[key] = Giant(name.strip(), parent.strip())
    return Giants(by_key)


@functools.lru_cache(maxsize=1)
def default_giants() -> Giants:
    """The shipped list, loaded once."""
    return load_giants()


def giants_by_company(conn: sqlite3.Connection, owner: Callable[[int], int], giants: Giants | None = None
                      ) -> dict[int, Giant]:
    """The giants-list entry of each survivor whose family is known by a listed name: its stored name, a name alias
    (never a board, FEIN or LinkedIn key) or a `company_name_key` row. `owner` maps a company to its survivor;
    `giants` defaults to the shipped list."""
    giants = giants if giants is not None else default_giants()
    keys: dict[int, set[str]] = {}
    for r in conn.execute("SELECT company_id, name FROM company"):
        keys.setdefault(owner(r["company_id"]), set()).add(name_key(r["name"]))
    marks = ", ".join("?" for _ in NAME_ALIAS_SOURCES)
    for r in conn.execute(f"SELECT company_id, alias FROM company_alias WHERE source IN ({marks})",
                          NAME_ALIAS_SOURCES):
        keys.setdefault(owner(r["company_id"]), set()).add(name_key(r["alias"]))
    for r in conn.execute("SELECT company_id, name_key FROM company_name_key"):
        keys.setdefault(owner(r["company_id"]), set()).add(r["name_key"])
    out: dict[int, Giant] = {}
    for cid, names in keys.items():
        hit = giants.match(names - {""})
        if hit is not None:
            out[cid] = hit
    return out
