"""Board addresses that are gone (job plan step 8, his rule of 2026-12-21: "nothing gets missed: late is fine, but
everything must come through"): give each company its new board, or say why it has none, from a CSV of findings.

`python -m outreach.sources reboard --csv PATH [--dry-run]`. One line per dead board, columns (any order, extras
ignored):

- `board_id`: the board whose address is gone. It must be active and its last read an error, so a board that reads
  well is never touched.
- `action`: `replace`, `detach` or `note`.
- `new_board`: for `replace`, the board address the company's own site links to now (`https://jobs.ashbyhq.com/x`).
- `linked_from`: for `replace`, the page on the company's own site that links to it. Only a board the company's own
  site names is certain; anything less stays on the check-by-hand list, never in this file.
- `why`: for `detach`, one of `wrong_match` (the board was another company's), `closed` (the company shut down or
  was bought), `not_hiring` (its site lists no jobs and no board), `own_site` (it lists jobs on its own site, with
  no board Knock reads), `tenant_gone` (the careers system closed this board: every address on it, its front page
  and robots.txt included, answers 403 or 404, while the system's other boards read; Recruitee's careers-analytics,
  2026-12-22; it says nothing about the company: it may list jobs somewhere else), `duplicate` (another
  board of the same company reads well, or waits out a pause, and lists its jobs) or `stopped` (he said it stopped
  hiring or closed, from Needs you).
- `evidence`: what was read and where, one or two sentences. Required. For `note`, the note itself.

`note` (Dec 22) records what a check by hand found for a board that stays as it is (a board found but not certain,
the company's own site still linking the dead address, nothing found yet) as a `board` / `checked_by_hand` event. The
board's Needs-you item ("Job boards that moved") shows the newest one. It changes nothing else.

`replace` gives the company the new board through `add_board` (found on its careers page, due at once), stops reading
the old one and closes its open postings by hand (the new board lists them again under its own ids), and records a
`board` / `replaced` event with the evidence. When the company already has the new board, only the old one stops.
`detach` stops reading the old board, closes its open postings by hand and records a `board_detached` event with the
reason and the evidence. Nothing is deleted, the company is never closed or removed here (that is his call), and a
second run changes nothing. A new board that another company already has never moves: the old board stops with
`same_company` and one merge question asks him whether the two are one company.
"""
from __future__ import annotations

import csv
import hashlib
import sqlite3
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

from outreach.identity import follow_merged, raise_merge_candidate
from outreach.sources.ats_detect import detect_ats
from outreach.sources.boards import BoardRef, add_board
from outreach.store import append_event, transaction, utcnow

__all__ = ["ReboardRow", "ReboardLine", "Reboard", "WHYS", "NOTE_KIND", "read_rows", "reboard", "replace_dead_board",
           "detach_dead_board"]

ACTOR = "claude"
WHYS = ("wrong_match", "closed", "not_hiring", "own_site", "tenant_gone", "duplicate", "stopped")
NOTE_KIND = "checked_by_hand"  # the event a `note` line records
_COLUMNS = ("board_id", "action", "new_board", "linked_from", "why", "evidence")


@dataclass(frozen=True)
class ReboardRow:
    board_id: int
    action: Literal["replace", "detach", "note"]
    evidence: str
    new_board: str = ""
    linked_from: str = ""
    why: str = ""


@dataclass
class ReboardLine:
    board_id: int
    company: str | None
    result: Literal["replaced", "detached", "merge", "noted", "unchanged", "failed"]
    old: str = ""
    new: str = ""
    closed_postings: int = 0
    note: str = ""


@dataclass
class Reboard:
    dry_run: bool
    lines: list[ReboardLine] = field(default_factory=list)

    def to_json(self) -> dict:
        counts: dict[str, int] = {}
        for line in self.lines:
            counts[line.result] = counts.get(line.result, 0) + 1
        return {"job": "reboard", "status": "failed" if counts.get("failed") else "ok", "dry_run": self.dry_run,
                "counts": counts, "lines": [asdict(line) for line in self.lines]}


class _DryRun(Exception):
    pass


def read_rows(path: Path) -> list[ReboardRow]:
    """The CSV's lines, or `ValueError` naming the first bad line. Every line is checked before any write."""
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        header = {(name or "").strip().lower() for name in reader.fieldnames or ()}
        missing = [c for c in ("board_id", "action", "evidence") if c not in header]
        if missing:
            raise ValueError(f"{path}: missing column {', '.join(missing)}")
        rows: list[ReboardRow] = []
        for number, raw in enumerate(reader, start=2):
            cells = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
            rows.append(_row(cells, f"{path} line {number}"))
    seen: set[int] = set()
    for row in rows:
        if row.board_id in seen:
            raise ValueError(f"{path}: board {row.board_id} is on more than one line")
        seen.add(row.board_id)
    return rows


def _row(cells: dict[str, str], where: str) -> ReboardRow:
    try:
        board_id = int(cells.get("board_id", ""))
    except ValueError:
        raise ValueError(f"{where}: board_id {cells.get('board_id')!r} is not a number") from None
    action, evidence = cells.get("action", ""), cells.get("evidence", "")
    if not evidence:
        raise ValueError(f"{where}: evidence is required")
    if action == "replace":
        new, linked = cells.get("new_board", ""), cells.get("linked_from", "")
        if not new or not linked:
            raise ValueError(f"{where}: replace needs new_board and linked_from (the company's own page that links it)")
        if not detect_ats(new):
            raise ValueError(f"{where}: {new!r} is not a board Knock reads")
        return ReboardRow(board_id, "replace", evidence, new_board=new, linked_from=linked)
    if action == "detach":
        why = cells.get("why", "")
        if why not in WHYS:
            raise ValueError(f"{where}: why {why!r} is not one of {', '.join(WHYS)}")
        return ReboardRow(board_id, "detach", evidence, why=why)
    if action == "note":
        return ReboardRow(board_id, "note", evidence)
    raise ValueError(f"{where}: action {action!r} is not replace, detach or note")


def _close_open(conn: sqlite3.Connection, board_id: int, now: str) -> int:
    return conn.execute("UPDATE posting SET closed_at = ?, close_reason = 'hand' WHERE board_id = ? "
                        "AND closed_at IS NULL", (now, board_id)).rowcount


def _owner(conn: sqlite3.Connection, ats: str, token: str) -> int | None:
    row = conn.execute("SELECT company_id FROM board WHERE ats = ? AND token = ?", (ats, token)).fetchone()
    row = row or conn.execute("SELECT company_id FROM company_alias WHERE alias_key = lower(?)",
                              (f"{ats}:{token}",)).fetchone()
    return row[0] if row else None


def _dead(conn: sqlite3.Connection, board_id: int) -> tuple[sqlite3.Row | None, ReboardLine | None]:
    """The board and its company's name, or the line that says why it is left as it is: no such board, already off,
    or its last read was not an error (a board that reads well is never touched)."""
    old = conn.execute("SELECT b.board_id, b.company_id, b.ats, b.token, b.active, b.last_read, c.name "
                       "FROM board b JOIN company c ON c.company_id = b.company_id WHERE b.board_id = ?",
                       (board_id,)).fetchone()
    if old is None:
        return None, ReboardLine(board_id, None, "failed", note="no such board")
    line = ReboardLine(board_id, old["name"], "unchanged", old=f"{old['ats']}:{old['token']}")
    if not old["active"]:
        line.note = "the board is already off"
        return None, line
    if old["last_read"] != "error":
        line.result, line.note = "failed", f"its last read was {old['last_read'] or 'never'}, not an error: left as is"
        return None, line
    return old, None


def detach_dead_board(conn: sqlite3.Connection, board_id: int, *, why: str, evidence: str, now: str,
                      actor: str = ACTOR, key: str | None = None, extra: dict | None = None) -> ReboardLine:
    """Stop reading a board whose address is gone, close its open postings by hand and record a `board_detached`
    event with `why` and `evidence`. Only a board whose last read failed; a second call changes nothing. The caller
    owns the transaction. `key` is the event's idempotency key (`reboard:<board_id>` by default)."""
    if why not in WHYS:
        raise ValueError(f"why {why!r} is not one of {', '.join(WHYS)}")
    old, left = _dead(conn, board_id)
    if left is not None:
        return left
    line = ReboardLine(board_id, old["name"], "detached", old=f"{old['ats']}:{old['token']}")
    conn.execute("UPDATE board SET active = 0 WHERE board_id = ?", (board_id,))
    line.closed_postings = _close_open(conn, board_id, now)
    append_event(conn, entity="board", entity_id=board_id, company_id=old["company_id"], kind="board_detached",
                 actor=actor, at=now,
                 detail={"why": why, "evidence": evidence, "closed": line.closed_postings, "source": "reboard",
                         **(extra or {})},
                 idempotency_key=key or f"reboard:{board_id}")
    return line


def replace_dead_board(conn: sqlite3.Connection, board_id: int, ref: BoardRef, *, linked_from: str, evidence: str,
                       now: str, actor: str = ACTOR, via: str = "reboard", found_by: str = "careers_page",
                       key: str | None = None) -> ReboardLine:
    """Give the company of a board whose address is gone the board `ref` (through `add_board`, due at once), stop the
    old board and close its open postings by hand, and record a `board` / `replaced` event with the evidence. A new
    board another company already reads never moves: the old board stops (`same_company`) and one merge question is
    raised. Only a board whose last read failed; a second call changes nothing. The caller owns the transaction.
    `key` is the event's idempotency key (`reboard:<board_id>` by default)."""
    old, left = _dead(conn, board_id)
    if left is not None:
        return left
    line = ReboardLine(board_id, old["name"], "unchanged", old=f"{old['ats']}:{old['token']}")
    key = key or f"reboard:{board_id}"
    company = follow_merged(conn, old["company_id"])
    line.new = f"{ref.ats}:{ref.token}"
    if line.new == line.old:
        line.result, line.note = "failed", "the new board is the old one"
        return line
    owner = _owner(conn, ref.ats, ref.token)
    if owner is not None and follow_merged(conn, owner) != company:
        # Another live row already reads the new board: most likely the same company twice. The board never moves;
        # the dead one stops, and one merge question asks him.
        owner = follow_merged(conn, owner)
        name = conn.execute("SELECT name FROM company WHERE company_id = ?", (owner,)).fetchone()
        named = f"{name[0] if name else 'another company'} (#{owner})"
        conn.execute("UPDATE board SET active = 0 WHERE board_id = ?", (board_id,))
        line.closed_postings = _close_open(conn, board_id, now)
        raise_merge_candidate(conn, company, owner, "same_board",
                              f"{old['name']}'s board {line.old} is gone and its own site links {line.new}, "
                              f"which {named} has")
        append_event(conn, entity="board", entity_id=board_id, company_id=old["company_id"],
                     kind="board_detached", actor=actor, at=now,
                     detail={"why": "same_company", "evidence": evidence, "new": line.new, "owner": owner,
                             "linked_from": linked_from, "closed": line.closed_postings, "source": "reboard"},
                     idempotency_key=key)
        line.result = "merge"
        line.note = f"the new board is read for {named}: old board stopped, merge question raised"
        return line
    added = add_board(conn, company, ref, via=via, matched_on=found_by if via == "reboard" else linked_from,
                      found_by=found_by, actor=actor, now=now)
    if added == "conflict":
        line.result, line.note = "failed", "the new board belongs to another company: nothing moved"
        return line
    conn.execute("UPDATE board SET active = 1, next_read_at = NULL WHERE ats = ? AND token = ?", (ref.ats, ref.token))
    conn.execute("UPDATE board SET active = 0 WHERE board_id = ?", (board_id,))
    line.closed_postings = _close_open(conn, board_id, now)
    if added == "exists":
        line.note = "the company already had the new board"
    append_event(conn, entity="board", entity_id=board_id, company_id=company, kind="replaced", actor=actor,
                 at=now, detail={"old": line.old, "new": line.new, "closed_postings": line.closed_postings,
                                 "linked_from": linked_from, "evidence": evidence, "source": "reboard",
                                 "text": f"New board {line.new}, linked from {linked_from}"},
                 idempotency_key=key)
    line.result = "replaced"
    return line


def _note(conn: sqlite3.Connection, row: ReboardRow, now: str) -> ReboardLine:
    """Record what a check by hand found for the board, once per board and text."""
    board = conn.execute("SELECT b.board_id, b.company_id, b.ats, b.token, c.name FROM board b "
                         "JOIN company c ON c.company_id = b.company_id WHERE b.board_id = ?",
                         (row.board_id,)).fetchone()
    if board is None:
        return ReboardLine(row.board_id, None, "failed", note="no such board")
    digest = hashlib.sha256(row.evidence.encode("utf-8")).hexdigest()[:16]
    added = append_event(conn, entity="board", entity_id=row.board_id, company_id=board["company_id"],
                         kind=NOTE_KIND, actor=ACTOR, at=now, detail={"text": row.evidence, "source": "reboard"},
                         idempotency_key=f"reboard-note:{row.board_id}:{digest}")
    return ReboardLine(row.board_id, board["name"], "noted" if added else "unchanged",
                       old=f"{board['ats']}:{board['token']}")


def _line(conn: sqlite3.Connection, row: ReboardRow, now: str) -> ReboardLine:
    if row.action == "note":
        return _note(conn, row, now)
    if row.action == "detach":
        return detach_dead_board(conn, row.board_id, why=row.why, evidence=row.evidence, now=now)
    return replace_dead_board(conn, row.board_id, detect_ats(row.new_board)[0], linked_from=row.linked_from,
                              evidence=row.evidence, now=now)


def reboard(conn: sqlite3.Connection, rows: list[ReboardRow], *, dry_run: bool = False,
            now: str | None = None) -> Reboard:
    """Run every line in one transaction (see the module docstring). `dry_run` runs it and rolls it back."""
    now = now or utcnow()
    report = Reboard(dry_run=dry_run)
    try:
        with transaction(conn):
            for row in rows:
                report.lines.append(_line(conn, row, now))
            if dry_run:
                raise _DryRun
    except _DryRun:
        pass
    return report
