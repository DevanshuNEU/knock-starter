"""`GET /api/health`, `GET /api/health/jobs/{job}`, `GET /api/health/board-sites` and `GET /api/health/job-sources`."""
from typing import get_args

from fastapi import APIRouter, Depends, Request, Response

from outreach.api import views
from outreach.api.clock import Clock, get_clock
from outreach.api.db import read_conn
from outreach.api.errors import ApiProblem
from outreach.api.models.health import (
    BoardSite,
    ComebackTest,
    FailedBoard,
    HealthView,
    JobKind,
    JobRunSummary,
    JobSourcesView,
    OffSource,
    OutSource,
    WorkdayGate,
)
from outreach.api.queries import jobs
from outreach.api.queries.sending import sender_summary
from outreach.crawl.comeback import comeback_views
from outreach.crawl.config import load_crawl_config
from outreach.crawl.sweep import gate_views
from outreach.pipeline.source_health import WINDOW_DAYS, source_health

router = APIRouter(prefix="/health", tags=["health"])


@router.get("", response_model=HealthView)
def health(request: Request, clock: Clock = Depends(get_clock)) -> HealthView:
    now = clock()
    old_sender = request.app.state.old_sender_loaded()  # outside the read: it may ask launchctl
    with read_conn(request) as conn:
        return HealthView(
            as_of=now,
            store=jobs.store_info(conn),
            jobs=jobs.last_runs(conn, now),
            read_queue=jobs.read_queue_status(conn, now),
            boards=jobs.board_counts(conn, now),
            watched_pages=jobs.watched_page_counts(conn, now),
            sender=sender_summary(conn, now, old_sender_loaded=old_sender),
        )


@router.get("/jobs/{job}", response_model=list[JobRunSummary])
def health_job(job: str, request: Request, clock: Clock = Depends(get_clock)) -> list[JobRunSummary]:
    if job not in get_args(JobKind):
        raise ApiProblem("not_found", f"There is no job called {job}.")
    now = clock()
    with read_conn(request) as conn:
        return jobs.runs_of(conn, job, now)


@router.get("/board-sites", response_model=list[BoardSite])
def board_sites(request: Request, clock: Clock = Depends(get_clock)) -> list[BoardSite]:
    """The failing job sites Today's Broken card lists (`jobs.failing_sites`). Read only."""
    now = clock()
    with read_conn(request) as conn:
        return jobs.failing_sites(conn, now)


@router.get("/job-sources", response_model=JobSourcesView)
async def job_sources(request: Request) -> Response:
    """Board health on Today (job plan step 8): every job source out for more than a day, grouped by what failed,
    with how long, the fitting jobs a month it listed before, and what happens next; the readers off on purpose; and
    each gated Workday data center's canary and sweep state (job plan step 3), and the daily test of a system its owner
    took down. Read only."""
    def compute(now: str, _) -> JobSourcesView:
        cfg = load_crawl_config()
        with read_conn(request) as conn:
            health = source_health(conn, now, cfg)
            gates = gate_views(conn, now, cfg)
            comebacks = comeback_views(conn, now, cfg)
        return JobSourcesView(
            as_of=now, window_days=WINDOW_DAYS,
            failing=[OutSource(kind=s.kind, ats=s.ats, site=s.site, next=s.next, boards=s.boards,
                               out_since=s.out_since, failing_since=s.failing_since,
                               fitting_per_month=s.fitting_per_month, until=s.until, next_try_at=s.next_try_at,
                               companies=[FailedBoard(company_id=i, company=n) for i, n in s.companies])
                     for s in health.failing],
            off=[OffSource(site=o.site, reason=o.reason, boards=o.boards) for o in health.off],
            gates=[WorkdayGate(dc=g.dc, state=g.state, good_days=g.good_days, canary_days=g.canary_days,
                               until=g.until, boards=g.boards, tier_a=g.tier_a, requests_week=g.requests_week,
                               last_at=g.last_at, last_good=g.last_good, next_at=g.times.next_at,
                               jobs_at=g.times.jobs_at, opens_at=g.times.opens_at, gives_up_at=g.times.gives_up_at)
                   for g in gates],
            comebacks=[ComebackTest(ats=c.ats, state=c.state, next_at=c.next_at, last_at=c.last_at, names=c.names,
                                    failed=c.failed, back_by=c.back_by) for c in comebacks])

    return await views.serve(request, JobSourcesView, compute)
