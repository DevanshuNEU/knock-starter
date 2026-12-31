"""`python -m outreach.interviews`: the Interviewing questions' dry run and his interview outcomes file.

`questions` (#349) opens the store read only (`mode=ro`, `query_only`) and never writes. It prints one line per
question the Jobs page would ask, then the folders that ask nothing and why. A store one migration behind (no
`interview_answer` yet) reads as no answers.

`record` reads his interview outcomes file (`outcomes.py`: merges of closed duplicates and one interview record per
company) and prints what it would change, opening the store read only. With `--apply` it makes those changes in one
transaction through Knock's own writers; a second run changes nothing. A problem anywhere in the file stops the run
before any write.

`calls` (Dec 21) reads the last `--days` (30) of every account's mail for calls coming (`backfill`, `calls`): a
booked call, a calendar invite, a hiring system's next steps, his own reply picking a time. It prints each with its
company, date and kind, opening the store read only; `--apply` raises them on Today, where he keeps each one or says
Not a call. It reads real mail, so it runs only in the live checkout, like the sender's catch-up. Since Dec 22 it also
lists calls the mail cancels or moves (`changes`), and a Gmail read is paced under Gmail's per-user quota and waits
out rate limits; one that still stops part way lists what it read, saves its place in a small file next to the store
(`calls-read-place.dry-run.json` or `.apply.json`, so a dry run never moves an --apply run's place), exits 1 and says
so, and the next run goes on from there.

Like every command that opens the store, both refuse the live store outside the live checkout (`store.db.guard`); a
scratch `OUTREACH_DB` runs anywhere. Exit code 0, or 1 with the message on stderr.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

from outreach.interviews.folders import interview_root, outcomes_path, read_mock_companies
from outreach.interviews.match import NameIndex, match_mock
from outreach.interviews.outcomes import OutcomesError, apply, plan, read_file
from outreach.interviews.questions import OPEN, list_questions, read_answers
from outreach.review.errors import ReviewError
from outreach.store import utcnow
from outreach.store.db import StoreError, connect, db_path, guard, transaction


def _open_read_only(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def _lines(conn: sqlite3.Connection, root: Path) -> list[str]:
    lines = []
    for q in list_questions(conn, root):
        if q.step == "interviewing":
            lines.append(f"{q.text} A yes closes {q.choices[0].name} as Interviewing.")
        elif q.step == "which":
            lines.append(f"{q.text} " + "; ".join(f"{c.name} ({c.detail})" for c in q.choices) + ".")
        else:
            lines.append(f"{q.text}: waiting for the round and the next date.")
    answers = read_answers(conn)
    index = NameIndex(conn)
    unmatched, closed = [], []
    for mock in read_mock_companies(root):
        if mock.slug in answers:
            continue
        match = match_mock(conn, mock, index)
        if match.kind == "none":
            unmatched.append(mock.slug)
        elif not any(index.status[c] in OPEN for c in match.candidates):
            closed.append(mock.slug)
    if not lines:
        lines.append("No questions.")
    if unmatched:
        lines.append(f"No question: {', '.join(unmatched)} (no company in Knock with people on it).")
    if closed:
        lines.append(f"No question: {', '.join(closed)} (already closed).")
    return lines + ["Read only, nothing saved."]


def _counts(p) -> str:
    return f"Interviews counted: {p.interviews_before} now, {p.interviews_after} after."


def _record(path: str, file: Path, save: bool) -> int:
    try:
        outcomes = read_file(file)
    except OutcomesError as err:
        print("\n".join(err.problems), file=sys.stderr)
        return 1
    try:
        if not save:
            conn = _open_read_only(path)
            try:
                p = plan(conn, outcomes)
            finally:
                conn.close()
            print("\n".join(p.lines + [_counts(p)]))
            if p.problems:
                print("\n".join(p.problems + ["Nothing can be saved until these are fixed."]), file=sys.stderr)
                return 1
            print(f"{p.changes} {'change' if p.changes == 1 else 'changes'}. Dry run, nothing saved."
                  + (" Run again with --apply to save them." if p.changes else ""))
            return 0
        conn = connect(path)
        try:
            with transaction(conn):
                p = apply(conn, outcomes, now=utcnow())
        finally:
            conn.close()
    except OutcomesError as err:
        print("\n".join(err.problems + ["Nothing was saved."]), file=sys.stderr)
        return 1
    except ReviewError as err:
        print(f"{err.message} Nothing was saved.", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error, StoreError) as err:
        print(f"Could not record the outcomes: {err}. Nothing was saved.", file=sys.stderr)
        return 1
    print("\n".join(p.lines + [_counts(p)]))
    print(f"Saved {p.changes} {'change' if p.changes == 1 else 'changes'}." if p.changes else "Nothing to change.")
    return 0


def _calls(path: str, days: int, save: bool) -> int:
    import live_checkout
    from datetime import datetime, timedelta, timezone

    from outreach.interviews.backfill import read_accounts, report_lines, run
    from outreach.sending.__main__ import _clients
    from outreach.sending.config import load_config
    live_checkout.require_live("python -m outreach.interviews calls (it reads real mail)")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    cfg = load_config()
    conn = connect(path) if save else _open_read_only(path)
    try:
        place = Path(path).parent / f"calls-read-place.{'apply' if save else 'dry-run'}.json"
        batches, errors = read_accounts(conn, _clients(cfg), cfg, now - timedelta(days=days), now, cursor_file=place)
        report = run(conn, batches, utcnow(), apply=save)
    except (OSError, sqlite3.Error, StoreError) as err:
        print(f"Could not read the calls: {err}. Nothing was saved.", file=sys.stderr)
        return 1
    finally:
        conn.close()
    report.errors.update(errors)
    print("\n".join(report_lines(report)))
    return 1 if report.errors else 0


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m outreach.interviews",
                                description="Interviewing questions (#349) and his interview outcomes file.")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("questions", help="print the questions the Jobs page would ask; read only")
    rec = sub.add_parser("record", help="read the interview outcomes file into the store; a dry run unless --apply")
    rec.add_argument("--file", type=Path, help="the outcomes file (default: config.toml [interviews] outcomes)")
    rec.add_argument("--apply", action="store_true", help="save the changes (without it nothing is written)")
    cl = sub.add_parser("calls", help="read the last days of mail for calls coming; a dry run unless --apply")
    cl.add_argument("--days", type=int, default=30, help="how many days back to read (default 30)")
    cl.add_argument("--apply", action="store_true", help="raise the calls on Today (without it nothing is written)")
    args = p.parse_args(argv)
    path = db_path()
    guard(path)
    if args.command == "record":
        return _record(path, args.file or outcomes_path(), args.apply)
    if args.command == "calls":
        if not 1 <= args.days <= 90:
            print("--days must be from 1 to 90.", file=sys.stderr)
            return 1
        return _calls(path, args.days, args.apply)
    try:
        conn = _open_read_only(path)
        try:
            lines = _lines(conn, interview_root())
        finally:
            conn.close()
    except (OSError, sqlite3.Error, RuntimeError) as err:
        print(f"Could not read the questions: {err}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
