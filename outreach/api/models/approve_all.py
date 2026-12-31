"""Approve all: the drafts he ticked, and how the run stands (`outreach.api.services.approve_all`)."""
from typing import Annotated, Literal

from pydantic import Field, field_validator

from outreach.api.models.base import Wire, WireRequest

MAX_DRAFTS = 20_000
Whole = Annotated[int, Field(ge=1, le=2**53 - 1)]


class ApproveAllBody(WireRequest):
    """`[message id, the revision he saw]` for each draft: short, so a page that closes can still send thousands."""

    drafts: list[tuple[Whole, Whole]] = Field(min_length=1, max_length=MAX_DRAFTS)
    # When the list he ticked was read: a draft whose person got another address since then is refused.
    seen_at: str | None = Field(default=None, pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    @field_validator("drafts")
    @classmethod
    def _once_each(cls, drafts):
        if len({mid for mid, _ in drafts}) != len(drafts):
            raise ValueError("each draft may be named once")
        return drafts


class ApproveRefusal(Wire):
    message_id: int
    touch_id: int | None  # None when there is no such email any more
    person_name: str
    company_name: str
    reason: str


class ApproveRun(Wire):
    id: str
    # interrupted: Knock restarted halfway. failed: an error ended it. In both the rest are still drafts.
    state: Literal["running", "done", "stopped", "interrupted", "failed"]
    total: int
    done: int  # approved and refused
    approved: int  # what the store has
    refused: list[ApproveRefusal]
    started_at: str


class ApproveAllView(Wire):
    run: ApproveRun | None
