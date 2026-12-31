"""The Posts page (#341): `GET /api/posts`, `POST /api/posts/clip` and `POST /api/posts/{id}/mark`.

A clip reads X (one oEmbed request) before it takes the store's write lock, so a slow X never holds the store.
"""
from fastapi import APIRouter, Depends, Request, Response

from outreach.api.clock import Clock, get_clock
from outreach.api.db import read_conn
from outreach.api.errors import ApiProblem
from outreach.api.idempotency import WriteCtx, run_write
from outreach.api.models.base import Empty
from outreach.api.models.posts import ClipBody, MarkBody, PostRow, PostsView
from outreach.api.queries import posts as queries
from outreach.api.routers import row_id
from outreach.leads import xclip
from outreach.leads.store import set_status

router = APIRouter(prefix="/posts", tags=["posts"])


@router.get("", response_model=PostsView)
def posts_view(request: Request, clock: Clock = Depends(get_clock)) -> PostsView:
    now = clock()
    with read_conn(request) as conn:
        return queries.posts_view(conn, now)


def _render(conn, lead_id: int) -> PostRow:
    return queries.post_row(conn, lead_id)


@router.post("/clip", response_model=PostRow)
def clip_post(body: ClipBody, request: Request) -> Response:
    try:
        canonical, handle, status_id = xclip.normalize_post_url(body.url)
        with read_conn(request) as conn:
            seen = xclip.seen_clip(conn, status_id)
        read = None if seen is not None else xclip.read_clip(xclip.make_client(), canonical, handle, status_id)
    except xclip.ClipRefused as refused:
        raise ApiProblem("blocked", refused.message) from refused

    def op(ctx: WriteCtx) -> int:
        if read is None:
            return seen
        lead, warning = read
        return xclip.store_clip(ctx.conn, lead, warning, ctx.now)

    return run_write(request, op, render=_render)


@router.post("/{lead_id}/mark", response_model=Empty)
def mark_post(body: MarkBody, request: Request, lead_id: int = row_id()) -> Response:
    def op(ctx: WriteCtx) -> Empty:
        if not set_status(ctx.conn, lead_id, body.status, ctx.now):
            raise ApiProblem("not_found", "That post is not in Knock.")
        return Empty()

    return run_write(request, op)
