"""The Interviewing questions the Jobs page asks (#349). Reading them writes nothing.

For each mock folder he has not answered: one `one` match whose company is still open (candidate, backlog or
working) asks "Interviewing at Corvia?"; a `many` match asks "Interviewing at Sunbury? Which one?" with each open
company as a choice. A folder whose companies are all closed or removed asks nothing: there is nothing left to stop.
Folders that would ask about the same companies ask once, as one question (both "retold-ai" and "retold-brandon"
name Retold AI). After his yes, one card per company asks the round and the next date until he saves or skips them.

A store without `interview_answer` (one migration behind, read only by the dry run) reads as no answers.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from outreach.interviews.folders import read_mock_companies
from outreach.interviews.match import NameIndex, match_mock

__all__ = ["Choice", "Question", "list_questions", "read_answers", "OPEN"]

OPEN = ("candidate", "backlog", "working")


@dataclass(frozen=True)
class Choice:
    company_id: int
    name: str
    detail: str  # "2 people, emailing": tells two records with one name apart


@dataclass(frozen=True)
class Question:
    folder: str  # the folder the answer names; any of `folders` answers the same question
    folders: tuple[str, ...]
    step: Literal["interviewing", "which", "details"]
    text: str
    choices: tuple[Choice, ...]


def read_answers(conn: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    """His answers by folder; empty on a store that does not have the table yet."""
    try:
        return {r["folder"]: r for r in conn.execute("SELECT * FROM interview_answer ORDER BY folder")}
    except sqlite3.OperationalError as err:
        if "no such table" in str(err):
            return {}
        raise


def _choice(index: NameIndex, names: dict[int, str], cid: int) -> Choice:
    n = index.people[cid]
    people = f"{n} person" if n == 1 else f"{n} people"
    return Choice(cid, names[cid], f"{people}, {'emailed' if cid in index.emailed else 'not emailed yet'}")


def list_questions(conn: sqlite3.Connection, root: Path) -> list[Question]:
    mocks = read_mock_companies(root)
    if not mocks:
        return []
    answers = read_answers(conn)
    index = NameIndex(conn)
    names = {r["company_id"]: r["name"] for r in conn.execute("SELECT company_id, name FROM company")}
    out: list[Question] = []
    asked: dict[tuple[int, ...], int] = {}  # the open companies of a question -> its place in `out`
    details: dict[int, int] = {}  # a company waiting for round and date -> its place in `out`
    for mock in mocks:
        done = answers.get(mock.slug)
        if done is not None:
            if done["answer"] == "yes" and done["details_at"] is None:
                cid = index.survivor(done["company_id"])
                if cid in details:
                    q = out[details[cid]]
                    out[details[cid]] = Question(q.folder, q.folders + (mock.slug,), q.step, q.text, q.choices)
                else:
                    details[cid] = len(out)
                    out.append(Question(mock.slug, (mock.slug,), "details", f"Interviewing at {names[cid]}",
                                        (_choice(index, names, cid),)))
            continue
        match = match_mock(conn, mock, index)
        open_ids = tuple(cid for cid in match.candidates if index.status[cid] in OPEN)
        if not open_ids:
            continue
        if open_ids in asked:
            q = out[asked[open_ids]]
            out[asked[open_ids]] = Question(q.folder, q.folders + (mock.slug,), q.step, q.text, q.choices)
            continue
        choices = tuple(_choice(index, names, cid) for cid in open_ids)
        if match.kind == "one":
            step, text = "interviewing", f"Interviewing at {names[open_ids[0]]}?"
        else:
            step, text = "which", f"Interviewing at {names[match.candidates[0]]}? Which one?"
        asked[open_ids] = len(out)
        out.append(Question(mock.slug, (mock.slug,), step, text, choices))
    return out
