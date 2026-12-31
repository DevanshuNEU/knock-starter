"""Sent outside Knock (#354): `GET /api/own-sent` is the one grouped question the Jobs page asks about people he
emailed by hand that Knock could still cold-email; `POST /api/own-sent/answer` is his Add (Knock knows them and never
cold-emails them) or his Dismiss (that group never comes back). Reading writes nothing; each answer is one
`run_write`."""
from fastapi import APIRouter, Request, Response

from outreach.api.db import read_conn
from outreach.api.idempotency import run_write
from outreach.api.models.own_sent import OwnSentAnswerBody, OwnSentAnswered, OwnSentView
from outreach.api.queries import own_sent as queries

router = APIRouter(prefix="/own-sent", tags=["own-sent"])


@router.get("", response_model=OwnSentView)
def own_sent_question(request: Request) -> OwnSentView:
    """The question, newest email first. Never cached: the sender's own-mail read changes it every 30 minutes."""
    with read_conn(request) as conn:
        return queries.view(conn)


@router.post("/answer", response_model=OwnSentAnswered)
def answer_own_sent(body: OwnSentAnswerBody, request: Request) -> Response:
    return run_write(request, lambda ctx: queries.answer(ctx, body))
