from outreach.api.models.plan import NoteDraft
import sqlite3
from collections.abc import Sequence

from outreach.api.errors import ApiProblem
from outreach.api.idempotency import WriteCtx
from outreach.api.queries import plan as queries
from outreach.api.queries.outcomes import NOT_SAVED
from outreach.plan.config import PlanConfig
from outreach.plan.drafts import confirm_reason, save_linkedin_draft


def _bad(text: str) -> ApiProblem:
    return ApiProblem("bad_request", f"{text} {NOT_SAVED}")


def _note_row(conn: sqlite3.Connection, note_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM linkedin_draft WHERE draft_id = ?", (note_id,)).fetchone()
    if row is None:
        raise ApiProblem("not_found", f"There is no note {note_id}.")
    return row


def _note_changed() -> ApiProblem:
    return ApiProblem("conflict", f"The note changed since you loaded it. {NOT_SAVED}")


def save_note(ctx: WriteCtx, note_id: int, text: str, reason_line: str, revision: int, cfg: PlanConfig,
              banned: Sequence) -> NoteDraft:
    """His edit, through #15's `save_linkedin_draft(saved_by='owner')` with the stored facts: a changed reason line
    becomes `written`, the checks are redone as his text (no reason line or fact rule from Claude's draft, and the
    facts' `in_note` read from his text), and Claude's prepare can never overwrite it after this."""
    conn = ctx.conn
    stored = _note_row(conn, note_id)
    if not text.strip():
        raise _bad("A note needs some text.")
    try:
        save_linkedin_draft(conn, person_id=stored["person_id"], body=text, reason_line=reason_line,
                            facts=queries.stored_facts(stored), saved_by="owner", revision=revision, cfg=cfg,
                            banned=banned)
    except LookupError:
        raise _note_changed() from None
    return queries.note_by_id(conn, note_id, cfg)


def confirm_note(ctx: WriteCtx, note_id: int, revision: int, cfg: PlanConfig, banned: Sequence) -> NoteDraft:
    """His key on the reason line: #15's `confirm_reason` (`confirmed`, `saved_by 'owner'`)."""
    conn = ctx.conn
    _note_row(conn, note_id)
    try:
        confirm_reason(conn, note_id, revision, cfg=cfg, banned=banned)
    except LookupError:
        raise _note_changed() from None
    except ValueError:
        raise _bad("There is no reason line to confirm. Write one first.") from None
    return queries.note_by_id(conn, note_id, cfg)
