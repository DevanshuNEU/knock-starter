"""Set up job alerts (Dec 22): `GET /api/job-alerts` lists the Workday boards Knock cannot read, for him to set an
email job alert on each, with what the alert reader has read; `POST /api/job-alerts/{board_id}` is his tick ("alert
set") or taking it back. Shown on Needs you, never counted in its badge. Reading writes nothing; a tick is one
`run_write`."""
from fastapi import APIRouter, Request, Response

from outreach.api.db import read_conn
from outreach.api.idempotency import run_write
from outreach.api.models.job_alerts import JobAlertMarkBody, JobAlertMarked, JobAlertsView
from outreach.api.queries import job_alerts as queries
from outreach.api.routers import row_id

router = APIRouter(prefix="/job-alerts", tags=["job-alerts"])


@router.get("", response_model=JobAlertsView)
def job_alerts(request: Request) -> JobAlertsView:
    with read_conn(request) as conn:
        return queries.view(conn)


@router.post("/{board_id}", response_model=JobAlertMarked)
def mark_job_alert(body: JobAlertMarkBody, request: Request, board_id: int = row_id()) -> Response:
    return run_write(request, lambda ctx: queries.mark(ctx, board_id, body))
