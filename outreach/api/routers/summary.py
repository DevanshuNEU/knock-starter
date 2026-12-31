"""`GET /api/summary`: Knock's own numbers in one read for tools outside the web app (`docs/api-summary.md`). A heavy
view (`outreach.api.views`): it reads the Outbox and Needs you whole."""
from fastapi import APIRouter, Request, Response

from outreach.api import views
from outreach.api.db import read_conn
from outreach.api.models.summary import KnockSummary
from outreach.api.queries import summary
from outreach.sending.config import load_config

router = APIRouter(tags=["summary"])


@router.get("/summary", response_model=KnockSummary)
async def knock_summary(request: Request) -> Response:
    def compute(now: str, old_sender: bool) -> KnockSummary:
        cfg = load_config()
        with read_conn(request) as conn:
            return summary.knock_summary(conn, now, cfg, old_sender_loaded=old_sender)

    # The old mailer check runs before the read opens: it may ask launchctl.
    return await views.serve(request, KnockSummary, compute, request.app.state.old_sender_loaded)
