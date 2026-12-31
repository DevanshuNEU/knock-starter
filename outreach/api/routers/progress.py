"""`GET /api/progress`: what he did and what came of it (the Jobs page's outreach line reads it)."""
from fastapi import APIRouter, Request, Response

from outreach.api import views
from outreach.api.db import read_conn
from outreach.api.models.progress import ProgressView
from outreach.api.queries import progress

router = APIRouter(tags=["progress"])


@router.get("/progress", response_model=ProgressView)
async def progress_view(request: Request) -> Response:
    def compute(now: str, _) -> ProgressView:
        with read_conn(request) as conn:
            return progress.progress_view(conn, now, request.app.state.config)

    return await views.serve(request, ProgressView, compute)
