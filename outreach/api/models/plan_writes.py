from pydantic import Field

from outreach.api.models.base import WireRequest

NOTE_TEXT_MAX = 3000  # far over any note limit: an over-long note is saved with its block check, not refused
REASON_MAX = 500


class SaveNoteBody(WireRequest):
    text: str = Field(max_length=NOTE_TEXT_MAX)
    reason_line: str = Field(max_length=REASON_MAX)
    revision: int = Field(ge=1)


class ConfirmReasonBody(WireRequest):
    revision: int = Field(ge=1)
