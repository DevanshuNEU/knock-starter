"""Job boards that moved (Dec 22, his words: "if the job boards aren't working then let me know. Just add them to the
Needs You page. I'll go to it and let you know why the job board isn't working and where they shifted to. We can't
afford to lose any kind of a job."). His rule: nothing gets missed, late is fine.

One `board_moved` item per company whose board address is gone (board health's `dead`: a 404, a redirect off the
board, a token the site no longer knows, out for more than a day). The Needs-you sweep raises it (`sync_board_moved`),
so a board that dies later asks on its own; it clears itself when no dead board is left (the board reads again, or
it was replaced or stopped another way). The item names the company's first dead board; its answers act on every
dead board the company has when he answers.

His three answers, each one write unit that settles the item:

- `answer_link`: the careers link he pastes. Knock works out the board from it (`ats_detect`, plus a Jobvite list
  page) and saves it through reboard's own path (`replace_dead_board`: the new board is added, due at once, the dead
  one stops and its open postings close by hand; a board another company already reads raises one merge question and
  never moves). A link with no board Knock knows becomes the company's watched careers page (the page watcher reads it
  weekly and raises "Careers page changed"), and the dead board stops with `own_site`. A board kind Knock has no
  reader for is saved and its page watched too. Settled `field_edited`.
- `answer_stopped`: "stopped hiring or closed". The dead boards stop (`detach_dead_board`, why `stopped`) with his word
  as the evidence. Nothing is deleted and the company stays as it is. Settled `field_edited`.
- `answer_not_now`: kept as it is. Settled `marked_ok` (Undo takes it back), and the sweep asks again once
  `[moved_boards] not_now_days` have passed and the board is still dead.

These are his to answer but never urgent: `kinds.needs_him` is false for them, so they never count red (PR 357), and
the page groups them under "Job boards that moved".
"""
from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Literal
from urllib.parse import urlsplit

from outreach.pipeline.source_health import OutBoard, out_boards
from outreach.review import words
from outreach.review.config import ReviewConfig, load_review_config
from outreach.review.errors import ReviewError
from outreach.review.hand import NOT_SAVED
from outreach.review.items import clear_item, get_item, raise_item, resolve_item, unit
from outreach.sources.ats_detect import detect_ats, detect_unsupported
from outreach.sources.boards import BoardRef
from outreach.sources.reboard import detach_dead_board, replace_dead_board
from outreach.store import append_event
from outreach.store.timefmt import ISO_FMT, iso_utc, utcnow

__all__ = ["KIND", "RAISED_BY", "KEY_PREFIX", "NOTE_EVENT", "Found", "Answered", "dead_by_company", "sync_board_moved",
           "board_of_link", "answer_link", "answer_stopped", "answer_not_now", "checked_by_hand", "board_address",
           "readable"]

KIND = "board_moved"
RAISED_BY = "crawler"  # the crawler's reads found the address gone
KEY_PREFIX = "board-moved:"
NOTE_EVENT = "checked_by_hand"  # reboard's `note` line (outreach.sources.reboard.NOTE_KIND)
CLEARED_NOTE = "No board address of this company is gone any more."
_JOBVITE = re.compile(r"(?<![\w.-])jobs\.jobvite\.com/([a-z0-9][a-z0-9-]*)", re.I)
# The public address of a board, by its system, for the item to open.
_ADDRESS = {
    "ashby": "https://jobs.ashbyhq.com/{t}", "greenhouse": "https://job-boards.greenhouse.io/{t}",
    "lever": "https://jobs.lever.co/{t}", "workable": "https://apply.workable.com/{t}",
    "smartrecruiters": "https://jobs.smartrecruiters.com/{t}", "rippling": "https://ats.rippling.com/{t}/jobs",
    "gem": "https://jobs.gem.com/{t}", "recruitee": "https://{t}.recruitee.com", "breezy": "https://{t}.breezy.hr",
    "bamboohr": "https://{t}.bamboohr.com/careers", "teamtailor": "https://{t}.teamtailor.com",
    "pinpoint": "https://{t}.pinpointhq.com", "jazzhr": "https://{t}.applytojob.com",
    "careers_site": "https://{t}", "jobvite": "https://jobs.jobvite.com/{t}/jobs",
}


def board_address(ats: str, token: str) -> str | None:
    """The board's public web address, or None when Knock cannot build one."""
    if ats == "teamtailor" and "." in token:  # a Teamtailor site on the company's own domain
        return f"https://{token}"
    if ats == "workday" and "/" in token:
        tenant, site = token.split("/", 1)
        return f"https://{tenant}.myworkdayjobs.com/{site}"
    if ats == "oracle_orc" and "/" in token:
        host, site = token.split("/", 1)
        return f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}"
    pattern = _ADDRESS.get(ats)
    return pattern.format(t=token) if pattern else None


def readable(conn: sqlite3.Connection, ats: str) -> bool:
    """Whether Knock reads boards of this kind now: a reader exists and is not switched off."""
    from outreach.crawl.ats import supported_ats
    from outreach.crawl.comeback import live_config
    from outreach.crawl.config import load_crawl_config
    from outreach.crawl.daily.config import READER_OF, daily_kinds, load_daily_config

    if ats in daily_kinds():
        return READER_OF.get(ats) not in load_daily_config().off
    return ats in supported_ats() and live_config(conn, load_crawl_config()).reads(ats)


def dead_by_company(conn: sqlite3.Connection, now: str, company_ids: Collection[int] | None = None
                    ) -> dict[int, list[OutBoard]]:
    """Each live company's boards whose address is gone, by company id, the boards by id. A company on the no-go list
    is left out: it needs no new link."""
    barred = {r[0] for r in conn.execute("SELECT company_id FROM no_go WHERE company_id IS NOT NULL "
                                          "AND lifted_at IS NULL")}
    wanted = None if company_ids is None else set(company_ids)
    found: dict[int, list[OutBoard]] = {}
    for board in out_boards(conn, now):
        if board.kind != "dead" or board.company_id in barred or (wanted is not None and board.company_id not in wanted):
            continue
        found.setdefault(board.company_id, []).append(board)
    return found


def _when(text: str) -> datetime:
    return datetime.strptime(text, ISO_FMT).replace(tzinfo=timezone.utc)


def back_on(resolved_at: str, days: int) -> str:
    """When a Not now comes back: `days` after he said it (canonical UTC)."""
    return (_when(resolved_at) + timedelta(days=days)).strftime(ISO_FMT)


@dataclass(frozen=True)
class SyncResult:
    raised: int
    cleared: int


def sync_board_moved(conn: sqlite3.Connection, *, now: str, company_ids: Collection[int] | None = None,
                     cfg: ReviewConfig | None = None) -> SyncResult:
    """Raise one `board_moved` item for each company with a dead board and no open one, unless he said Not now less
    than `not_now_days` ago; clear the open ones whose company has no dead board left. Idempotent: the key is the
    first dead board (`board-moved:<board id>`), and after a Not now that ran out, `board-moved:<board id>:again:<the
    day he said it>`. An item the system cleared comes back open when the board dies again; one he answered with a
    link or Stopped stays settled (those boards are off, so they are never dead again)."""
    cfg = cfg or load_review_config()
    at = iso_utc(now)
    dead = dead_by_company(conn, at, company_ids)
    raised = cleared = 0
    with unit(conn):
        latest: dict[int, sqlite3.Row] = {}
        for row in conn.execute("SELECT * FROM review_item WHERE kind = ? ORDER BY created_at, review_id", (KIND,)):
            latest[row["company_id"]] = row
        for company_id in sorted(dead):
            boards = dead[company_id]
            last = latest.get(company_id)
            if last is not None and last["state"] == "open":
                continue
            lead = boards[0]
            key = f"{KEY_PREFIX}{lead.board_id}"
            if last is not None and last["resolution"] == "marked_ok":  # he said Not now
                if back_on(last["resolved_at"], cfg.not_now_days) > at:
                    continue
                key = f"{KEY_PREFIX}{lead.board_id}:again:{last['resolved_at'][:10]}"
            got = raise_item(conn, kind=KIND, company_id=company_id, board_id=lead.board_id,
                             reason=words.moved_reason(lead.ats, len(boards)), evidence_key=key,
                             raised_by=RAISED_BY, actor="system", now=at)
            raised += got.created or got.reopened
        for row in conn.execute("SELECT review_id, company_id FROM review_item WHERE kind = ? AND raised_by = ? "
                                "AND state = 'open' ORDER BY review_id", (KIND, RAISED_BY)).fetchall():
            if company_ids is not None and row["company_id"] not in company_ids:
                continue
            if row["company_id"] not in dead:
                cleared += clear_item(conn, row["review_id"], CLEARED_NOTE, at)
    return SyncResult(raised, cleared)


def checked_by_hand(conn: sqlite3.Connection, board_ids: Collection[int]) -> dict[int, str]:
    """The newest check-by-hand note of each board (reboard's `note` line), by board id."""
    ids = sorted(set(board_ids))
    if not ids:
        return {}
    rows = conn.execute(
        "SELECT entity_id, detail FROM event WHERE entity = 'board' AND kind = ? "
        "AND entity_id IN (SELECT value FROM json_each(?)) ORDER BY at, event_id",
        (NOTE_EVENT, json.dumps(ids))).fetchall()
    return {r[0]: json.loads(r[1]).get("text", "") for r in rows}


# ---------------------------------------------------------------------------------------------- his answers

@dataclass(frozen=True)
class Found:
    """What a pasted link turned out to be."""
    kind: Literal["board", "page"]
    ref: BoardRef | None  # the board, for `board`
    url: str  # the link as saved: scheme and host lower case, no fragment


@dataclass
class Answered:
    review_id: int
    revision: int
    result: Literal["board", "watched", "merge", "stopped", "not_now"]
    note: str  # the item's resolution note
    company_id: int
    new_board_id: int | None = None  # for `board`
    board: str | None = None  # `<ats>:<token>` for `board` and `merge`
    readable: bool = True  # whether Knock has a reader for the board
    back_on: str | None = None  # for `not_now`
    boards: list[int] = field(default_factory=list)  # the dead boards the answer acted on


def _bad(text: str) -> ReviewError:
    return ReviewError("bad_request", f"{text} {NOT_SAVED}")


_EXAMPLE = "Paste the careers page link, for example https://jobs.ashbyhq.com/company."


def board_of_link(text: str) -> Found:
    """The board a pasted link names, or the page itself when it names none. `bad_request` for text that is not a web
    address (a scheme other than http or https, no host, spaces inside)."""
    url = (text or "").strip()
    if not url:
        raise _bad(f"The link is empty. {_EXAMPLE}")
    if "://" not in url:
        url = f"https://{url}"
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname or "." not in parts.hostname or any(
            c.isspace() for c in url) or len(url) > 2000:
        raise _bad(f"That is not a web address. {_EXAMPLE}")
    url = parts._replace(scheme=parts.scheme.lower(), netloc=parts.netloc.lower(), fragment="").geturl()
    found = detect_ats(url)
    if found:
        return Found("board", found[0], url)
    jobvite = _JOBVITE.search(url)
    if jobvite:
        return Found("board", BoardRef("jobvite", jobvite.group(1).lower()), url)
    return Found("page", None, url)


def _open_item(conn: sqlite3.Connection, review_id: int, revision: int) -> sqlite3.Row:
    row = get_item(conn, review_id)
    if row["kind"] != KIND:
        raise ReviewError("not_allowed", "Only a job board that moved takes a new link, Stopped hiring or Not now.")
    if row["state"] == "resolved":
        raise ReviewError("not_allowed", "Already answered.")
    if row["revision"] != revision:
        raise ReviewError("conflict", f"This item changed since you loaded it. {NOT_SAVED}")
    return row


def _dead_boards(conn: sqlite3.Connection, row: sqlite3.Row, at: str) -> list[OutBoard]:
    """The company's boards whose address is gone now. None left: the item clears and `not_allowed` says why."""
    boards = dead_by_company(conn, at, [row["company_id"]]).get(row["company_id"], [])
    if not boards:
        raise ReviewError("not_allowed", "This company's board reads again, so there is nothing to replace. "
                                         "The item clears on the next sweep.")
    return boards


def _watch(conn: sqlite3.Connection, company_id: int, url: str) -> None:
    """The company's watched careers page is now `url`, due at once (a changed address starts over)."""
    conn.execute(
        "INSERT INTO watched_page(company_id, url) VALUES (?, ?) ON CONFLICT(company_id) DO UPDATE SET "
        "url = excluded.url, fingerprint = '', last_fetch_at = NULL, last_change_at = NULL, next_fetch_at = NULL, "
        "error_streak = 0 WHERE watched_page.url <> excluded.url", (company_id, url))


def _settle(conn: sqlite3.Connection, row: sqlite3.Row, *, resolution: str, note: str, revision: int, at: str,
            actor: str, detail: dict) -> int:
    new_revision = resolve_item(conn, row["review_id"], resolution=resolution, note=note, revision=revision, now=at)
    append_event(conn, entity="review_item", kind="resolved", actor=actor, entity_id=row["review_id"],
                 company_id=row["company_id"], at=at,
                 detail={"fix": detail.get("answer"), "resolution": resolution, "note": note, "settled": [], **detail},
                 idempotency_key=f"review-resolved:{row['review_id']}:{new_revision}")
    return new_revision


def answer_link(conn: sqlite3.Connection, review_id: int, link: str, *, revision: int, now: str | None = None,
                actor: str = "owner") -> Answered:
    """His careers link (see the module docstring). Refused before any write: a link that is not a web address
    (`bad_request`), the dead address itself (`bad_request`), a settled item or a stale revision."""
    at = iso_utc(now) if now else utcnow()
    with unit(conn):
        row = _open_item(conn, review_id, revision)
        found = board_of_link(link)
        boards = _dead_boards(conn, row, at)
        company_id = row["company_id"]
        evidence = f"He gave this link in Needs you: {found.url}"
        if found.kind == "page":
            unsupported = detect_unsupported(found.url)
            _watch(conn, company_id, found.url)
            for b in boards:
                detach_dead_board(conn, b.board_id, why="own_site", evidence=evidence, now=at, actor=actor,
                                  key=f"moved:{review_id}:{b.board_id}", extra={"linked_from": found.url})
            note = words.moved_page_note(found.url, unsupported[0] if unsupported else None)
            new_revision = _settle(conn, row, resolution="field_edited", note=note, revision=revision, at=at,
                                   actor=actor, detail={"answer": "link", "url": found.url, "watched": True,
                                                        "boards": [b.board_id for b in boards]})
            return Answered(review_id, new_revision, "watched", note, company_id, readable=False,
                            boards=[b.board_id for b in boards])
        ref = found.ref
        new = f"{ref.ats}:{ref.token}"
        for b in boards:
            if (b.ats, b.token.lower()) == (ref.ats, ref.token.lower()):
                raise _bad("That is the address that stopped working. Paste the link the company's own careers page "
                           "uses now.")
        lines = [replace_dead_board(conn, b.board_id, ref, linked_from=found.url, evidence=evidence, now=at,
                                    actor=actor, via="needs_you", found_by="hand",
                                    key=f"moved:{review_id}:{b.board_id}") for b in boards]
        failed = [ln for ln in lines if ln.result == "failed"]
        if failed:
            raise ReviewError("conflict", f"That board could not be saved: {failed[0].note}. {NOT_SAVED}")
        can_read = readable(conn, ref.ats)
        if not can_read:
            _watch(conn, company_id, found.url)
        merged = [ln for ln in lines if ln.result == "merge"]
        board_row = conn.execute("SELECT board_id, company_id FROM board WHERE ats = ? AND token = ?",
                                 (ref.ats, ref.token)).fetchone()
        if merged:
            owner = conn.execute("SELECT name FROM company WHERE company_id = ?",
                                 (board_row["company_id"],)).fetchone() if board_row else None
            note = words.moved_merge_note(ref.ats, ref.token, owner[0] if owner else "another company")
            result = "merge"
        else:
            note = words.moved_board_note(ref.ats, ref.token, can_read)
            result = "board"
        new_revision = _settle(conn, row, resolution="field_edited", note=note, revision=revision, at=at,
                               actor=actor, detail={"answer": "link", "url": found.url, "new_board": new,
                                                    "new_board_id": board_row["board_id"] if board_row else None,
                                                    "readable": can_read, "merge": bool(merged),
                                                    "boards": [b.board_id for b in boards]})
        return Answered(review_id, new_revision, result, note, company_id,
                        new_board_id=board_row["board_id"] if board_row else None, board=new, readable=can_read,
                        boards=[b.board_id for b in boards])


def answer_stopped(conn: sqlite3.Connection, review_id: int, said: str = "", *, revision: int,
                   now: str | None = None, actor: str = "owner") -> Answered:
    """"Stopped hiring or closed": every dead board of the company stops, with his word as the evidence. Nothing is
    deleted; the company itself stays as it is (closing it is a separate call of his)."""
    at = iso_utc(now) if now else utcnow()
    said = words.clean(" ".join((said or "").split()))[:500]
    with unit(conn):
        row = _open_item(conn, review_id, revision)
        boards = _dead_boards(conn, row, at)
        evidence = "He said in Needs you that it stopped hiring or closed" + (f": {said}" if said else ".")
        for b in boards:
            detach_dead_board(conn, b.board_id, why="stopped", evidence=evidence, now=at, actor=actor,
                              key=f"moved:{review_id}:{b.board_id}")
        note = words.moved_stopped_note(said)
        new_revision = _settle(conn, row, resolution="field_edited", note=note, revision=revision, at=at,
                               actor=actor, detail={"answer": "stopped", "said": said,
                                                    "boards": [b.board_id for b in boards]})
        return Answered(review_id, new_revision, "stopped", note, row["company_id"],
                        boards=[b.board_id for b in boards])


def answer_not_now(conn: sqlite3.Connection, review_id: int, *, revision: int, now: str | None = None,
                   actor: str = "owner", cfg: ReviewConfig | None = None) -> Answered:
    """Not now: nothing changes on the boards; the item settles as ok and the sweep asks again after
    `not_now_days`. Undo from Resolved takes it back."""
    cfg = cfg or load_review_config()
    at = iso_utc(now) if now else utcnow()
    with unit(conn):
        row = _open_item(conn, review_id, revision)
        until = back_on(at, cfg.not_now_days)
        note = words.moved_not_now_note(until)
        new_revision = _settle(conn, row, resolution="marked_ok", note=note, revision=revision, at=at, actor=actor,
                               detail={"answer": "not_now", "back_on": until})
        return Answered(review_id, new_revision, "not_now", note, row["company_id"], back_on=until)
