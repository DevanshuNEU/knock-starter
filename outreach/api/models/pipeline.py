"""The sidebar's scorecard line (#153), part of `GET /api/shell`."""
from typing import Literal

from outreach.api.models.base import Wire


class PipelineLine(Wire):
    """The sidebar's scorecard line: `text` from the newest card, `alarms` the texts of the alarms that hold, `tone`
    `bad` when there is any alarm, else `idle`."""
    text: str
    alarms: list[str]
    tone: Literal["bad", "idle"]
