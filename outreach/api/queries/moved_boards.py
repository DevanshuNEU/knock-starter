"""Job boards that moved, for Needs you (Dec 22, `outreach.review.moved`): what each item shows, the boards he gave
this week, and the HTTP side of his three answers.

Reads build one `MovedBoard` per `board_moved` item from board health (`source_health.out_boards`) in a few queries for
the whole list. The answers are `review.moved`'s, inside `run_write`; this module holds no SQL that writes.
"""
from __future__ import annotations

import json
import sqlite3
from urllib.parse import quote_plus

from outreach.api.errors import ApiProblem
from outreach.api.idempotency import WriteCtx
from outreach.api.models.company import MovedBoard, MovedBoardAddress
from outreach.api.models.needs_you import BoardGiven, MovedAnswerBody, MovedAnswered
from outreach.api.queries.company import ATS_LABELS
from outreach.api.queries.outcomes import by_ids
from outreach.outcomes.windows import day_bounds_utc, week_bounds
from outreach.pipeline.source_health import OutBoard, fitting_before, open_and_fitting
from outreach.review import moved
from outreach.review.errors import ReviewError
from outreach.review.words import gone_words

__all__ = ["moved_boards", "covered_boards", "boards_given", "answer"]


def _label(ats: str) -> str:
    return ATS_LABELS.get(ats, ats.replace("_", " ").title())


def _address(board: OutBoard, notes: dict[int, str]) -> MovedBoardAddress:
    return MovedBoardAddress(board_id=board.board_id, system=_label(board.ats), token=board.token,
                             address=moved.board_address(board.ats, board.token), error=gone_words(board.ats, board.error),
                             out_since=board.out_since, found=notes.get(board.board_id))


def _as_out(row: sqlite3.Row) -> OutBoard:
    """The board an item names, when board health no longer lists it as dead (it clears on the next sweep)."""
    return OutBoard(board_id=row["board_id"], company_id=row["company_id"], company="", ats=row["ats"],
                    token=row["token"], error=row["last_error"],
                    out_since=row["last_good_read_at"] or row["streak_since"] or row["created_at"],
                    failing_since=row["streak_since"] or row["created_at"], kind="dead",
                    site=row["ats"])


def moved_boards(conn: sqlite3.Connection, rows: list[sqlite3.Row], now: str) -> dict[int, MovedBoard]:
    """A `MovedBoard` for each `board_moved` row, by review id: the company's dead boards now (or, when none is left,
    the board the item names), what a check by hand found, the fitting jobs a month they cost, and where to look."""
    items = [r for r in rows if r["kind"] == moved.KIND]
    if not items:
        return {}
    companies = {r["company_id"] for r in items}
    dead = moved.dead_by_company(conn, now, companies)
    named = {b["board_id"]: b for b in by_ids(conn, "SELECT * FROM board WHERE board_id IN ({ids})",
                                              {r["board_id"] for r in items if r["board_id"] is not None})}
    boards: dict[int, list[OutBoard]] = {}
    for r in items:
        boards[r["review_id"]] = dead.get(r["company_id"]) or (
            [_as_out(named[r["board_id"]])] if r["board_id"] in named else [])
    notes = moved.checked_by_hand(conn, {b.board_id for bs in boards.values() for b in bs})
    fitting = fitting_before(conn, [(b.board_id, b.out_since) for bs in dead.values() for b in bs])
    names = {c["company_id"]: c["name"] for c in by_ids(
        conn, "SELECT company_id, name FROM company WHERE company_id IN ({ids})", companies)}
    domains = {d["company_id"]: d["value"] for d in by_ids(
        conn, "SELECT company_id, value FROM company_fact WHERE fact = 'domain' AND company_id IN ({ids})",
        companies)}
    out = {}
    for r in items:
        listed = boards[r["review_id"]]
        domain = (domains.get(r["company_id"]) or "").strip().lower()
        name = names.get(r["company_id"], "")
        out[r["review_id"]] = MovedBoard(
            boards=[_address(b, notes) for b in listed],
            fitting_per_month=sum(fitting.get(b.board_id, 0) for b in listed),
            site=f"https://{domain}" if domain and "." in domain and " " not in domain else None,
            search=f"https://www.google.com/search?q={quote_plus(f'{name} careers jobs')}")
    return out


def covered_boards(conn: sqlite3.Connection, rows: list[sqlite3.Row], now: str) -> set[int]:
    """The boards an open `board_moved` item already asks about: the company's dead boards. A board item about one of
    them (unreadable, empty) is the same question, so Needs you lists it once, as the moved board."""
    companies = {r["company_id"] for r in rows if r["kind"] == moved.KIND}
    if not companies:
        return set()
    return {b.board_id for bs in moved.dead_by_company(conn, now, companies).values() for b in bs} | {
        r["board_id"] for r in rows if r["kind"] == moved.KIND and r["board_id"] is not None}


def _given(conn: sqlite3.Connection, review_id: int, company_id: int, company: str, at: str,
           detail: dict) -> BoardGiven | None:
    """What one link he gave turned out to be, with the new board's read state now."""
    url = detail.get("url") or ""
    if detail.get("watched"):
        return BoardGiven(review_id=review_id, company=company, company_id=company_id, at=at, result="watched",
                          system=None, token=None, url=url, state="watched", open_jobs=None, fitting=None)
    new = detail.get("new_board") or ""
    ats, _, token = new.partition(":")
    if not ats:
        return None
    result = "merge" if detail.get("merge") else "board"
    board = conn.execute("SELECT board_id, last_read FROM board WHERE ats = ? AND token = ?", (ats, token)).fetchone()
    counts = open_and_fitting(conn, [board["board_id"]]).get(board["board_id"], (0, 0)) if board else (0, 0)
    if result == "merge":
        state = "merge"
    elif not detail.get("readable", True):
        state = "no_reader"
    elif board is None or board["last_read"] is None:
        state = "waiting"
    elif board["last_read"] == "error":
        state = "failed"
    else:
        state = "read"
    shown = state in ("read", "merge")
    return BoardGiven(review_id=review_id, company=company, company_id=company_id, at=at, result=result,
                      system=_label(ats), token=token, url=url, state=state,
                      open_jobs=counts[0] if shown else None, fitting=counts[1] if shown else None)


def boards_given(conn: sqlite3.Connection, now: str) -> list[BoardGiven]:
    """The careers links he gave a job board that moved this New York week, newest first, each with what it turned
    out to be and, once Knock read the new board, its open jobs and how many fit him."""
    monday, sunday = week_bounds(now)
    start, end = day_bounds_utc(monday)[0], day_bounds_utc(sunday)[1]
    rows = conn.execute(
        "SELECT r.review_id, r.company_id, r.resolved_at, c.name, (SELECT e.detail FROM event e "
        "WHERE e.entity = 'review_item' AND e.entity_id = r.review_id AND e.kind = 'resolved' "
        "ORDER BY e.event_id DESC LIMIT 1) AS detail FROM review_item r JOIN company c ON c.company_id = r.company_id "
        "WHERE r.kind = ? AND r.state = 'resolved' AND r.resolution = 'field_edited' "
        "AND r.resolved_at >= ? AND r.resolved_at < ? ORDER BY r.resolved_at DESC, r.review_id DESC",
        (moved.KIND, start, end)).fetchall()
    out = []
    for r in rows:
        detail = json.loads(r["detail"]) if r["detail"] else {}
        if detail.get("answer") != "link":
            continue
        given = _given(conn, r["review_id"], r["company_id"], r["name"], r["resolved_at"], detail)
        if given is not None:
            out.append(given)
    return out


def answer(ctx: WriteCtx, review_id: int, body: MovedAnswerBody) -> tuple[MovedAnswered, bool]:
    """His answer, by `owner`, at the write's clock, and whether the crawl job should start after the commit (a new
    board Knock reads, so it is read at once)."""
    conn = ctx.conn
    try:
        if body.answer == "link":
            done = moved.answer_link(conn, review_id, body.url, revision=body.revision, now=ctx.now)
        elif body.answer == "stopped":
            done = moved.answer_stopped(conn, review_id, body.said, revision=body.revision, now=ctx.now)
        else:
            done = moved.answer_not_now(conn, review_id, revision=body.revision, now=ctx.now)
    except ReviewError as err:
        raise ApiProblem(err.code, err.message) from None
    given = None
    if done.result in ("board", "watched", "merge"):
        name = conn.execute("SELECT name FROM company WHERE company_id = ?", (done.company_id,)).fetchone()
        detail = {"url": moved.board_of_link(body.url).url, "watched": done.result == "watched",
                  "new_board": done.board, "merge": done.result == "merge", "readable": done.readable}
        given = _given(conn, review_id, done.company_id, name[0] if name else "", ctx.now, detail)
    kick = done.result == "board" and done.readable
    return MovedAnswered(id=review_id, revision=done.revision, result=done.result, note=done.note, given=given,
                         back_on=done.back_on), kick
