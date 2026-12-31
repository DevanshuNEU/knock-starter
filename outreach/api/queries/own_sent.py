"""Sent outside Knock (#354): the question for the Jobs page and his answers, mapped to the API's models and errors.
The groups and the writes are `outreach.sending.own_people`'s; this maps them to plain words."""
import sqlite3
from datetime import datetime

from outreach.api.errors import ApiProblem
from outreach.api.idempotency import WriteCtx
from outreach.api.models.own_sent import OwnSentAnswerBody, OwnSentAnswered, OwnSentGroup, OwnSentView
from outreach.sending import own_people
from outreach.store.timefmt import ISO_FMT


def _day(iso: str) -> str:
    at = datetime.strptime(iso, ISO_FMT)
    return f"{at:%b} {at.day}"


def _people(n: int) -> str:
    return f"{n} {'person' if n == 1 else 'people'}"


def _group(g: own_people.OwnGroup) -> OwnSentGroup:
    return OwnSentGroup(key=g.key, name=g.name, detail=f"{_people(len(g.addresses))}, last emailed {_day(g.last_sent)}",
                        addresses=list(g.addresses), can_add=g.can_add)


def view(conn: sqlite3.Connection) -> OwnSentView:
    groups = own_people.open_groups(conn)
    if not groups:
        return OwnSentView(text="", groups=[], other=[])
    people = sum(len(g.addresses) for g in groups)
    since = _day(min(g.first_sent for g in groups))
    return OwnSentView(
        text=f"You emailed {_people(people)} outside Knock since {since}. Add them so Knock never cold-emails them?",
        groups=[_group(g) for g in groups if not g.likely_not_job],
        other=[_group(g) for g in groups if g.likely_not_job])


def answer(ctx: WriteCtx, body: OwnSentAnswerBody) -> OwnSentAnswered:
    try:
        result = own_people.answer(ctx.conn, body.keys, add=body.add, now=ctx.now)
    except own_people.OwnSentError as err:
        raise ApiProblem(err.code, err.message) from None
    return OwnSentAnswered(added=result.added, dismissed=result.dismissed)
