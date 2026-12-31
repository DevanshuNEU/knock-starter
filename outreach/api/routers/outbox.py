"""The Outbox: its reads (`GET /api/outbox`, `/api/outbox/compare`, `/api/outbox/{touchId}`) and its writes
(`POST /api/messages/{id}/save`, `/approve`, `/priority`, `/unapprove`, `/skip`,
`/settle`, `POST /api/touches/{id}/reply-kind`).
Approve takes his Send next or Send now with it; `/priority` changes it on an email already approved.
`POST /api/outbox/approve-all` approves the drafts he ticked, on the server (`services.approve_all`).

Every write runs in `run_write` and answers with the thread's `OutboxDetail`. Approve is the one route that makes a
message `approved` (#9 safety blocks enforced here, never only in the page): the mail server is looked up before any
transaction, the checks run on current data inside it, and a refusal stores the fresh checks in a second short
transaction. Whether the old mailer is loaded is asked before any transaction opens (it may run `launchctl`).
"""
import json
import sqlite3

from anyio import to_thread
from fastapi import APIRouter, Depends, Query, Request, Response

from outreach.api.models.base import Empty, Wire
from outreach.api.queries.replies import missing_imports
from outreach.api import mx, views
from outreach.api.clock import Clock, get_clock
from outreach.api.db import busy_problem, connect_for, is_busy, read_conn
from outreach.api.errors import ApiProblem
from outreach.api.idempotency import KEY_HEADER, run_write
from outreach.api.models.approve_all import ApproveAllBody, ApproveAllView
from outreach.api.models.outbox import DraftCompare, OutboxDetail, OutboxItem, OutboxView
from outreach.api.models.outbox_writes import (ApproveBody, ImportActionBody, MessageRevisionBody, PriorityBody,
                                               ReplyKindBody, SaveMessageBody, SettleBody)
from outreach.api.queries import outbox as queries
from outreach.api.routers import MAX_ID, row_id
from outreach.api.services import outbox as service
from outreach.api.services.approve_all import Approvals
from outreach.drafts.checks import load_banned
from outreach.h1b import lookup as h1b_lookup
from outreach.sending.config import load_config
from outreach.store import transaction
from outreach.store.writes import append_event

router = APIRouter(tags=["outbox"])


@router.get("/outbox", response_model=OutboxView)
async def outbox(request: Request) -> Response:
    return await _list(request)


def _list(request: Request):
    """The Outbox list through the heavy views' cache, keyed as `GET /api/outbox` whatever route asks for it."""
    def compute(now: str, inputs: tuple[bool, tuple[int, int] | None]) -> OutboxView:
        old_sender, _ = inputs  # the H-1B list's stamp is only part of the cache key: a new build shows at once
        cfg = load_config()
        with read_conn(request) as conn:
            return queries.outbox_view(conn, now, cfg, old_sender_loaded=old_sender)

    scope = {**request.scope, "path": LIST_PATH, "raw_path": LIST_PATH.encode(), "query_string": b""}
    return views.serve(Request(scope, request.receive), OutboxView, compute,
                       lambda: (request.app.state.old_sender_loaded(), h1b_lookup.stamp()), first=True)


LIST_PATH = "/api/outbox"


# Declared before /outbox/{touch_id}, which would otherwise take "compare" as an id.
@router.get("/outbox/compare", response_model=DraftCompare)
def compare_drafts(request: Request, message_id: int = Query(alias="messageId", ge=1, le=MAX_ID),
                   other_message_id: int = Query(alias="otherMessageId", ge=1, le=MAX_ID)) -> DraftCompare:
    with read_conn(request) as conn:
        return queries.compare(conn, message_id, other_message_id)


# Declared before /outbox/{touch_id} too.
@router.get("/outbox/approve-all", response_model=ApproveAllView)
def approve_all_status(request: Request) -> ApproveAllView:
    """The newest approve all run: how far it is, or how it ended."""
    with read_conn(request) as conn:
        return ApproveAllView(run=request.app.state.approvals.view(conn))


# One thread. Its row is the Outbox list's own (the list's cached answer, the one `GET /api/outbox` gives, so its
# `sortKey` and schedule are the list's); only the thread's own parts are read here. Opening a thread right after the
# list builds nothing twice, and the next thread costs one thread. (A comment, not a docstring: the API schema in
# web/openapi.json stays as it was.)
@router.get("/outbox/{touch_id}", response_model=OutboxDetail)
async def outbox_detail(request: Request, touch_id: int = row_id(), clock: Clock = Depends(get_clock)) -> OutboxDetail:
    listed = json.loads((await _list(request)).body)
    found = next((i for i in listed["items"] if i["touchId"] == touch_id), None)
    now, cfg = clock(), load_config()
    if found is None:
        # The held list can lag a quiet commit (`stale_seconds`), so a thread written since is not in it yet: build
        # this one thread the long way, as the writes do, before calling it missing.
        def fresh() -> OutboxDetail | None:
            old_sender = request.app.state.old_sender_loaded()
            with read_conn(request) as conn:
                return queries.outbox_detail(conn, touch_id, now, cfg, old_sender_loaded=old_sender)

        detail = await to_thread.run_sync(fresh)
        if detail is None:
            raise ApiProblem("not_found", f"There is no email thread {touch_id}.")
        return detail
    item = OutboxItem.model_validate(found)

    def read() -> OutboxDetail | None:
        old_sender = request.app.state.old_sender_loaded()
        with read_conn(request) as conn:
            return queries.thread_detail(conn, touch_id, item, now, cfg, old_sender_loaded=old_sender)

    detail = await to_thread.run_sync(read)
    if detail is None:
        raise ApiProblem("not_found", f"There is no email thread {touch_id}.")
    return detail


# ---------------------------------------------------------------------------------------------- writes

def _write(request: Request, change) -> Response:
    """`run_write` around `change(ctx) -> touch id`, answering with that thread as the list now shows it. The thread is
    built after the write commits (#326): it builds the whole Outbox, seconds on a full store, and inside the write it
    held the lock long enough for the crawler and the sender to give up on it."""
    cfg, old_sender = load_config(), request.app.state.old_sender_loaded()
    now = get_clock(request)()

    def render(conn: sqlite3.Connection, touch_id: int) -> OutboxDetail:
        detail = queries.outbox_detail(conn, touch_id, now, cfg, old_sender_loaded=old_sender)
        if detail is None:
            raise ApiProblem("not_found", f"There is no email thread {touch_id}.")
        return detail

    return run_write(request, change, render=render)


def _banned(request: Request) -> list:
    """Read before the transaction opens; an unusable list is [] and the checks block on it (fail closed)."""
    return load_banned(request.app.state.settings.banned_phrases)[0]


@router.post("/messages/{message_id}/save", response_model=OutboxDetail)
def save_message(body: SaveMessageBody, request: Request, message_id: int = row_id()) -> Response:
    banned = _banned(request)
    return _write(request, lambda ctx: service.save_message(ctx, message_id, body.subject, body.body, body.revision,
                                                            banned))


@router.post("/messages/{message_id}/approve", response_model=OutboxDetail)
def approve(body: ApproveBody, request: Request, message_id: int = row_id(),
            clock: Clock = Depends(get_clock)) -> Response:
    state = request.app.state
    with read_conn(request) as conn:
        domain = service.mail_domain_of(conn, message_id)
    if domain is not None:  # outside any transaction: a slow lookup never holds the store
        mx.ensure(state.settings, connect_for, domain, clock(), resolvers=state.mx_resolvers)
    banned = _banned(request)
    try:
        return _write(request, lambda ctx: service.approve_message(ctx, message_id, body.revision, banned,
                                                                   priority=body.priority, seen_to=body.to))
    except service.Blocked as blocked:
        _save_checks(request, blocked)
        raise ApiProblem("blocked", blocked.message, checks=blocked.checks) from None


def _save_checks(request: Request, blocked: service.Blocked) -> None:
    """The refused approve's second short transaction, so the next read shows what approve saw. A busy store is the
    `busy` envelope (try again); nothing else was written."""
    conn = connect_for(request.app.state.settings)
    try:
        with transaction(conn):
            service.save_blocked_checks(conn, blocked)
    except sqlite3.OperationalError as err:
        if is_busy(err):
            raise busy_problem() from err
        raise
    finally:
        conn.close()


@router.post("/outbox/approve-all", response_model=ApproveAllView)
def approve_all(body: ApproveAllBody, request: Request) -> Response:
    """His one click on the drafts he ticked: the server approves them itself, with the single approve's checks on
    each (`services.approve_all`), and answers at once. The click's `Idempotency-Key` names the run."""
    approvals = request.app.state.approvals
    try:
        return run_write(request, lambda ctx: approvals.reserve(ctx.conn, ctx.request_id, body.drafts, body.seen_at),
                         render=lambda conn, saved: _started(approvals, conn, saved))
    finally:  # `_started` starts the run once the click is saved; a click that was not saved gives its place back
        approvals.release(request.headers.get(KEY_HEADER, ""))


def _started(approvals: Approvals, conn: sqlite3.Connection, saved: dict) -> ApproveAllView:
    approvals.launch(saved["id"])
    return ApproveAllView(run=approvals.view(conn, saved["id"]))


@router.post("/outbox/approve-all/stop", response_model=ApproveAllView)
def stop_approve_all(request: Request) -> Response:
    """His Stop: what is approved stays approved, and the rest stay drafts."""
    approvals = request.app.state.approvals
    return run_write(request, lambda ctx: approvals.stop(),
                     render=lambda conn, _: ApproveAllView(run=approvals.view(conn)))


@router.post("/messages/{message_id}/priority", response_model=OutboxDetail)
def set_priority(body: PriorityBody, request: Request, message_id: int = row_id()) -> Response:
    """His Send next or Send now on an approved email, or back to normal."""
    return _write(request, lambda ctx: service.set_priority(ctx, message_id, body.priority, body.revision))


@router.post("/messages/{message_id}/unapprove", response_model=OutboxDetail)
def unapprove(body: MessageRevisionBody, request: Request, message_id: int = row_id()) -> Response:
    return _write(request, lambda ctx: service.unapprove_message(ctx, message_id, body.revision))


@router.post("/messages/{message_id}/settle", response_model=OutboxDetail)
def settle(body: SettleBody, request: Request, message_id: int = row_id()) -> Response:
    """His answer about an email Knock is not sure it sent: it went out, or it did not."""
    return _write(request, lambda ctx: service.settle_message(ctx, message_id, body.revision, body.went_out))


@router.post("/messages/{message_id}/skip", response_model=OutboxDetail)
def skip(body: MessageRevisionBody, request: Request, message_id: int = row_id()) -> Response:
    return _write(request, lambda ctx: service.skip_message(ctx, message_id, body.revision))


@router.post("/touches/{touch_id}/reply-kind", response_model=OutboxDetail)
def set_reply_kind(body: ReplyKindBody, request: Request, touch_id: int = row_id()) -> Response:
    return _write(request, lambda ctx: service.set_reply_kind(ctx, touch_id, body.kind, body.revision))


class ImportedReply(Wire):
    touch_id: int
    revision: int
    replied_at: str
    contact: str
    company: str


@router.get("/imported-replies")
def imported_replies(request: Request) -> list[ImportedReply]:
    with read_conn(request) as conn:
        return [ImportedReply(**dict(row)) for row in missing_imports(conn)]


@router.post("/imported-replies/{touch_id}", response_model=Empty)
def sort_import(request: Request, body: ImportActionBody, touch_id: int = row_id()) -> Response:
    def sort(ctx):
        row = next((r for r in missing_imports(ctx.conn) if r["touch_id"] == touch_id), None)
        if row is None or row["revision"] != body.revision:
            raise ApiProblem("conflict", "This imported reply changed. Reload the Outbox.")
        if body.kind == "clear":
            # His Clear on Today: the old import leaves the list with a record of what it was. No outcome is set
            # and no hold changes, since the reply was never in Knock's mail.
            append_event(ctx.conn, entity="touch", entity_id=touch_id, kind="import_cleared",
                         actor="owner", at=ctx.now, idempotency_key=ctx.event_key(0),
                         detail={"company": row["company"], "contact": row["contact"], "replied_at": row["replied_at"],
                                 "revision": body.revision, "source": "today"})
        else:
            service.set_reply_kind(ctx, touch_id, body.kind, body.revision)
        return Empty()

    return run_write(request, sort)
