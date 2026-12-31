"""His answers to the Interviewing questions (#349), each inside the caller's one transaction.

`answer` takes his yes (a company id, one of the question's choices) or his no (None). A yes closes that company
as Interviewing through `close`, which the API gives as its own `close_company` with reason interview (the same close
as his own; this package never imports the API); a no closes nothing. Either
way a row per folder of the question is stored, so none of those folders asks again. `save_details` keeps the round
and the next date he gives after a yes, or his skip. Nothing here runs without his click.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from outreach.interviews.questions import list_questions, read_answers
from outreach.store.writes import append_event

__all__ = ["InterviewError", "AnswerResult", "answer", "save_details", "CLOSE_NOTE", "ROUND_MAX"]

CLOSE_NOTE = "Interviewing (mock interview in the vault)"
ROUND_MAX = 80


class InterviewError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code  # not_allowed or bad_request
        self.message = message


@dataclass(frozen=True)
class AnswerResult:
    closed: list[str]  # the company he said yes to, when this answer closed it


def answer(conn: sqlite3.Connection, root: Path, folder: str, company_id: int | None, *, now: str,
           event_key: Callable[[int], str], close: Callable[[int, str], None]) -> AnswerResult:
    """`close(company_id, note)` closes one open company as Interviewing in this transaction; its events take
    `event_key(0)` and `event_key(1)`, and the answer's own event takes `event_key(2)`."""
    question = next((q for q in list_questions(conn, root) if folder in q.folders and q.step != "details"), None)
    if question is None:
        raise InterviewError("not_allowed", "There is no question about that company now. Nothing was saved.")
    choices = {c.company_id: c for c in question.choices}
    if company_id is not None and company_id not in choices:
        raise InterviewError("not_allowed", "That company is not one of the choices. Nothing was saved.")
    closed: list[str] = []
    if company_id is not None:
        close(company_id, CLOSE_NOTE)
        closed.append(choices[company_id].name)
    for slug in question.folders:
        conn.execute("INSERT INTO interview_answer(folder, answer, company_id, answered_at) VALUES (?, ?, ?, ?)",
                     (slug, "no" if company_id is None else "yes", company_id, now))
    append_event(conn, entity="company", entity_id=company_id, company_id=company_id, kind="interview_answered",
                 actor="owner", at=now, idempotency_key=event_key(2), detail={
                     "folders": list(question.folders), "answer": "no" if company_id is None else "yes",
                     "text": (f"Interviewing at {closed[0]}: yes" if closed
                              else f"Not interviewing at {question.choices[0].name}")})
    return AnswerResult(closed)


def _next_on(text: str | None) -> str | None:
    if text is None or not text.strip():
        return None
    try:
        return date.fromisoformat(text.strip()).isoformat()
    except ValueError:
        raise InterviewError("bad_request", "Pick a date for the next one, or leave it empty.") from None


def save_details(conn: sqlite3.Connection, folder: str, *, round_: str, next_on: str | None, skip: bool, now: str,
                 event_key: Callable[[int], str]) -> None:
    done = read_answers(conn).get(folder)
    adding_date = bool(done and next_on and not skip and not done["next_on"] and
                       (not done["round"] or done["round"] == round_))
    if done is None or done["answer"] != "yes" or (done["details_at"] is not None and not adding_date):
        raise InterviewError("not_allowed", "There is nothing to add for that company now. Nothing was saved.")
    if skip:
        round_text, day = "", None
    else:
        round_text, day = (round_ or "").strip(), _next_on(next_on)
        if len(round_text) > ROUND_MAX:
            raise InterviewError("bad_request", f"Say the round in {ROUND_MAX} characters or fewer.")
        if not round_text and day is None:
            raise InterviewError("bad_request", "Say the round or the date, or skip.")
    folders = [r["folder"] for r in conn.execute(
        "SELECT folder FROM interview_answer WHERE answer = 'yes' AND company_id = ? AND next_on IS NULL "
        "AND (details_at IS NULL OR (? AND round IN ('', ?)))",
        (done["company_id"], adding_date, round_text))]
    conn.executemany("UPDATE interview_answer SET round = ?, next_on = ?, details_at = ? WHERE folder = ?",
                     [(round_text, day, now, f) for f in folders])
    append_event(conn, entity="company", entity_id=done["company_id"], company_id=done["company_id"],
                 kind="interview_details", actor="owner", at=now, idempotency_key=event_key(0),
                 detail={"folders": folders, "round": round_text, "next_on": day, "skipped": skip,
                         "text": "Interview details skipped" if skip else "Interview details saved"})
