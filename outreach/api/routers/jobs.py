"""The job list (#156): `GET /api/jobs` and its two writes.

`GET /api/jobs` is open engineering postings, newest first, one page at a time (`outreach.pipeline.joblist` decides
which and in which order). `POST /api/jobs/{postingId}/pass` hides one posting and never its company;
`POST /api/jobs/{postingId}/applied` records that he applied online and takes the posting off the list (#218);
`POST /api/jobs/{postingId}/done` marks its company as reached (#195; its undo is in `company_writes`). Each write is
one `run_write`.

Check by hand (2026-12-21): `GET /api/jobs/by-hand` lists the big companies Knock cannot read politely right now, each
with its careers page, why, and when a posting of it last came through (`outreach.pipeline.by_hand`).

Apply today (job plan step 4, 2026-12-21): `GET /api/jobs/apply-today` is Today's short list, the Your level postings of
the last 48 hours, big companies first, then E-Verify or H-1B history, with how many he applied to today
(`outreach.pipeline.apply_today`). A read of its own, since the job list has no 48 hour window, no big employer flag on
a row, no rank and keeps closed companies. Read only; Mark applied is the job list's own write.

Check now (#194): `POST /api/jobs/check-now` records a request and, after the commit, starts the crawl job;
`GET /api/jobs/check` says how the check is going. The API never reads a job board itself.
"""
import logging
import threading

from fastapi import APIRouter, Query, Request, Response

from outreach.api import views
from outreach.api.clock import get_clock
from outreach.api.db import read_conn
from outreach.api.errors import ApiProblem
from outreach.api.idempotency import run_write
from outreach.api.models.jobs import (AppliedResult, ApplyRowWire, ApplyTodayView, ByHandCompanyWire, ByHandView,
                                      CheckNowResult, CheckStatus, DoneResult, JobH1b, JobSize, JobsView, JobView,
                                      JobWindow, JobWriteBody, PassJobResult)
from outreach.api.queries import jobs_list as queries
from outreach.api.routers import row_id
from outreach.api.services import check_now as check_service
from outreach.api.services import jobs as service
from outreach.h1b import lookup as h1b_lookup
from outreach.pipeline.apply_today import apply_today
from outreach.pipeline.config import load_pipeline_config
from outreach.pipeline.by_hand import by_hand
from outreach.pipeline.joblist import LEVELS, JobFilters, staffing_ids

log = logging.getLogger("outreach.api")
router = APIRouter(tags=["jobs"])

CURSOR_MAX = 200
# `levels`: a comma list of the job list's level chips (#213), each one of `joblist.LEVELS`, none repeated in meaning.
LEVELS_PATTERN = "^(" + "|".join(LEVELS) + ")(,(" + "|".join(LEVELS) + "))*$"


@router.get("/jobs", response_model=JobsView)
async def jobs(request: Request, view: JobView = "your_level", window: JobWindow = "30", size: JobSize = "any",
               not_contacted: bool = Query(False, alias="notContacted"), q: str = Query("", max_length=100),
               after: str | None = Query(None, max_length=CURSOR_MAX), limit: int = Query(50, ge=1, le=50),
               levels: str | None = Query(None, max_length=100, pattern=LEVELS_PATTERN), h1b: JobH1b = "any",
               one_row_per_company: bool = Query(False, alias="oneRowPerCompany"),
               company_id: int | None = Query(None, alias="companyId", ge=1)) -> Response:
    """The job list: open software postings at his level (or the higher levels, or every other role), newest first, 50 a
    page. `window`
    is days back (7, 30, 60, 90, any) or hours back (1h, 6h, 24h, #213); `levels` keeps only the chosen level chips.
    `h1b` is the H-1B chips (#309): `has` keeps companies the H-1B list holds, `none` the rest. `oneRowPerCompany` shows
    each company once, by its newest posting, with `moreRoles`; `companyId` lists one company's postings (the rows
    behind a "more roles")."""
    if h1b != "any" and not h1b_lookup.has_list():
        raise ApiProblem("conflict", "The H-1B list is not built yet, so the H-1B chips cannot filter. "
                                     "Set the chip to Any, or run the H-1B build.")
    hours = int(window[:-1]) if window.endswith("h") else 0
    days = 0 if hours or window == "any" else int(window)
    f = JobFilters(view=view, window_days=days, window_hours=hours, size=size, not_contacted=not_contacted, q=q,
                   levels=frozenset(levels.split(",")) if levels else frozenset(), h1b=h1b,
                   one_per_company=one_row_per_company, company_id=company_id)

    def compute(now: str, _) -> JobsView:
        with read_conn(request) as conn:
            try:
                return queries.jobs_view(conn, now, f, after, limit, shared_staffing(request, conn))
            except ValueError as err:
                raise ApiProblem("bad_request", "That page link is out of date. Reload the list.") from None

    return await views.serve(request, JobsView, compute, h1b_lookup.stamp, first=True)


@router.get("/jobs/apply-today", response_model=ApplyTodayView)
async def jobs_apply_today(request: Request) -> Response:
    """Apply today: every fitting posting of the last 48 hours, ranked, and today's applications against the aim."""
    def compute(now: str, _) -> ApplyTodayView:
        with read_conn(request) as conn:
            out = apply_today(conn, now, shared_staffing(request, conn))
        return ApplyTodayView(as_of=now, rows=[ApplyRowWire(**vars(r)) for r in out.rows],
                              applied_today=out.applied_today, target=out.target, h1b_known=out.h1b_known)

    return await views.serve(request, ApplyTodayView, compute, h1b_lookup.stamp)


_CREATE = threading.Lock()  # the first request of an app makes its holder


class _Staffing:
    """The staffing firms for one store version and one staffing config, held for every filter."""

    def __init__(self):
        self.lock = threading.Lock()
        self.key: object = None
        self.firms: frozenset[int] = frozenset()


def shared_staffing(request: Request, conn) -> frozenset[int] | None:
    """`staffing_ids(conn)`, computed once per store version and shared by every filter and page of the job list.

    The scan reads every open engineering posting (seconds on a full store) and changes only when the store does, but
    each filter, window, search or page is its own cached answer, so each one paid for it again. The version is the
    heavy views' own (`views.StoreVersion`: any commit by any connection and every write through the API move it), so
    a held answer is never older than the store it is read with. None (the list computes it itself) when the version
    cannot be read."""
    state = request.app.state
    version = state.view_cache.version.read()  # before the scan: the scan sees this store or a newer one
    if version is None:
        return None
    with _CREATE:
        held = getattr(state, "staffing", None)
        if held is None:
            held = state.staffing = _Staffing()
    key = (version, load_pipeline_config().staffing)
    with held.lock:
        if held.key == key:
            return held.firms
    firms = staffing_ids(conn)
    with held.lock:
        held.key, held.firms = key, firms
    return firms


@router.post("/jobs/{posting_id}/pass", response_model=PassJobResult)
def pass_job(body: JobWriteBody, request: Request, posting_id: int = row_id()) -> Response:
    return run_write(request, lambda ctx: service.pass_job(ctx, posting_id))


@router.post("/jobs/{posting_id}/applied", response_model=AppliedResult)
def applied(body: JobWriteBody, request: Request, posting_id: int = row_id()) -> Response:
    """Applied: he applied online to this posting. It leaves the job list for good and lists on Applied."""
    return run_write(request, lambda ctx: service.applied(ctx, posting_id))


@router.post("/jobs/{posting_id}/done", response_model=DoneResult)
def done(body: JobWriteBody, request: Request, posting_id: int = row_id()) -> Response:
    """Done: his mark that the posting's company has been reached. Undo is `/api/companies/{companyId}/reached/clear`."""
    return run_write(request, lambda ctx: service.done(ctx, posting_id))


@router.post("/jobs/check-now", response_model=CheckNowResult)
def check_now(body: JobWriteBody, request: Request) -> Response:
    """Check now: record the request, then start the crawl job. A request already waiting is not recorded again, but
    the job is started again; a check that is running is only reported. A replayed key starts nothing."""
    kick = []  # filled only when the write ran: a replay reads the stored answer and never reaches the op

    def op(ctx):
        answer, wanted = check_service.request_check(ctx)
        kick.append(wanted)
        return answer

    res = run_write(request, op)
    if not any(kick):
        return res
    try:
        state = request.app.state.kick_crawl()
    except Exception:  # the request is stored; the next crawl tick picks it up
        log.exception("check now: the crawl job could not be started")
        state = "not_live"
    answer = CheckNowResult.model_validate_json(res.body)
    if state == "started" or answer.state != "started":
        return res  # a request that was already waiting stays `running`, whatever the kick said
    answer.state = "not_live"  # recorded, but nothing was started
    return Response(content=answer.model_dump_json(by_alias=True), status_code=res.status_code,
                    media_type="application/json")


@router.get("/jobs/by-hand", response_model=ByHandView)
def jobs_by_hand(request: Request) -> ByHandView:
    """Check by hand: the big companies with no polite read right now, by name. Read only."""
    now = get_clock(request)()
    with read_conn(request) as conn:
        rows = by_hand(conn, now)
    return ByHandView(as_of=now, companies=[ByHandCompanyWire(**vars(c)) for c in rows])


@router.get("/jobs/check", response_model=CheckStatus)
def check_status(request: Request) -> CheckStatus:
    """How the check is going: idle, queued, running (with the crawler's counts) or done. Never cached."""
    with read_conn(request) as conn:
        return check_service.read_status(conn, get_clock(request)())
