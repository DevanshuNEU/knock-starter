"""Progress: the models named as #33's seam block in `web/src/api/types.ts`.

Every field the page shows is derived here (ruling 6): `enough` and `quiet`. A funnel row carries its denominator
(`from`), never a rate: `base` and the stage counts are counts, and the page decides whether a rate is honest to show.
"""
from typing import Literal

from pydantic import Field

from outreach.api.models.base import Wire

FunnelKey = Literal["requests", "accepts", "replies", "referrals", "interviews"]


class FunnelFrom(Wire):
    stage: FunnelKey
    count: int


class FunnelStage(Wire):
    stage: FunnelKey
    label: str
    count: int
    from_: FunnelFrom | None = Field(alias="from")  # what this stage is counted against; null for requests


class EffortLine(Wire):
    label: str
    count: int


class ProgressPeriod(Wire):
    label: str
    from_: str = Field(alias="from")  # first New York day, inclusive
    to: str                           # last New York day, inclusive
    stages: list[FunnelStage]
    effort: list[EffortLine]
    enough: bool
    quiet: bool


class BaseRates(Wire):
    since: str
    requests: int
    accepts: int
    replies: int
    median_days_to_reply: float | None
    enough: bool
    min_requests: int


class TodayProgress(Wire):
    planned: int
    done: int
    requests: int
    applications: int
    accepted: int
    replied: int


class ProgressView(Wire):
    as_of: str
    today: TodayProgress
    week: ProgressPeriod
    month: ProgressPeriod
    base: BaseRates
