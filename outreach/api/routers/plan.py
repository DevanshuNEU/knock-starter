from fastapi import APIRouter, Request, Response
from outreach.api.idempotency import run_write
from outreach.api.models.plan import NoteDraft
from outreach.api.models.plan_writes import ConfirmReasonBody, SaveNoteBody
from outreach.api.routers import row_id
from outreach.api.services import plan as service
from outreach.drafts.checks import load_banned
from outreach.plan.config import default_plan_config

router = APIRouter(tags=["plan"])


def _banned(request: Request, cfg) -> list:
    """The note scopes of the banned list the API is configured with (read outside the write's transaction). An
    unusable list comes back empty, and #15's `check_note` blocks every note on that."""
    return load_banned(request.app.state.settings.banned_phrases, scopes=tuple(cfg.get("note", "banned_scopes")))[0]


@router.put("/notes/{note_id}", response_model=NoteDraft)
def save_note(body: SaveNoteBody, request: Request, note_id: int = row_id()) -> Response:
    cfg = default_plan_config()
    banned = _banned(request, cfg)
    return run_write(request, lambda ctx: service.save_note(ctx, note_id, body.text, body.reason_line, body.revision,
                                                            cfg, banned))


@router.post("/notes/{note_id}/confirm", response_model=NoteDraft)
def confirm_reason(body: ConfirmReasonBody, request: Request, note_id: int = row_id()) -> Response:
    cfg = default_plan_config()
    banned = _banned(request, cfg)
    return run_write(request, lambda ctx: service.confirm_note(ctx, note_id, body.revision, cfg, banned))
