"""Needs you: `GET /api/needs-you`, `POST /api/review/{id}/resolve` (ok, edit, no-go or merge),
`POST /api/review/{id}/reopen` (take an ok, a no-go or a merge back), `POST /api/review/{id}/moved` (his answer to a
job board that moved: a careers link, stopped hiring or closed, or not now) and `POST /api/companies/{id}/unmerge`. The
writes are `outreach.review`'s, inside `run_write`. A link that gave a new board starts the crawl job after the commit,
as Check now does, so the board is read at once; the API never reads a board itself."""
import logging

from fastapi import APIRouter, Request, Response

from outreach.api import views
from outreach.api.db import read_conn
from outreach.api.idempotency import WriteCtx, run_write
from outreach.api.models.needs_you import (
    MovedAnswerBody, MovedAnswered, NeedsYouView, ReopenReviewBody, Reopened, ResolveReviewBody, ReviewResolved,
    UnmergeBody, Unmerged,
)
from outreach.api.queries import moved_boards
from outreach.api.queries import needs_you as queries
from outreach.api.routers import row_id

log = logging.getLogger("outreach.api")
router = APIRouter(tags=["needs-you"])


@router.get("/needs-you", response_model=NeedsYouView)
async def needs_you(request: Request) -> Response:
    def compute(now: str, _) -> NeedsYouView:
        with read_conn(request) as conn:
            return queries.needs_you_view(conn, now)

    return await views.serve(request, NeedsYouView, compute)


@router.post("/review/{review_id}/resolve", response_model=ReviewResolved)
def resolve_review(body: ResolveReviewBody, request: Request, review_id: int = row_id()) -> Response:
    def op(ctx: WriteCtx) -> ReviewResolved:
        return queries.resolve_review(ctx, review_id, body)

    return run_write(request, op)


@router.post("/review/{review_id}/reopen", response_model=Reopened)
def reopen_review(body: ReopenReviewBody, request: Request, review_id: int = row_id()) -> Response:
    def op(ctx: WriteCtx) -> Reopened:
        return Reopened(revision=queries.reopen_review(ctx, review_id, body.revision))

    return run_write(request, op)


@router.post("/review/{review_id}/moved", response_model=MovedAnswered)
def answer_moved(body: MovedAnswerBody, request: Request, review_id: int = row_id()) -> Response:
    """His answer to a job board that moved. A replayed key answers the same and starts nothing."""
    kick = []  # filled only when the write ran

    def op(ctx: WriteCtx) -> MovedAnswered:
        answered, wanted = moved_boards.answer(ctx, review_id, body)
        kick.append(wanted)
        return answered

    res = run_write(request, op)
    if any(kick):
        try:
            request.app.state.kick_crawl()
        except Exception:  # the board is saved and due now; the next crawl tick reads it
            log.exception("moved board: the crawl job could not be started")
    return res


@router.post("/companies/{company_id}/unmerge", response_model=Unmerged)
def unmerge_company(body: UnmergeBody, request: Request, company_id: int = row_id()) -> Response:
    def op(ctx: WriteCtx) -> Unmerged:
        return Unmerged(revision=queries.unmerge_company(ctx, company_id, body.revision))

    return run_write(request, op)
