"""The Done view: `DoneView` and `DoneCompany` as in `web/src/api/types.ts`."""
from typing import Literal

from outreach.api.models.base import Wire
from outreach.api.models.company import CompanyRef


Channel = Literal["inbound", "note_or_referral", "application", "cold_email"]
Stage = Literal["first_call", "past_first_call", "offer", "rejected", "closed_by_him", "ghosted"]


class DoneInterview(Wire):
    """His interview record for the company (migration 0027): how the first call came and where it stands."""

    channel: Channel
    channel_label: str
    stage: Stage
    stage_label: str
    outcome: str  # what came of it, '' when not known
    first_call_on: str | None  # a New York date


class DoneCompany(Wire):
    company: CompanyRef
    outcome: Literal["interview", "referral"]  # interview for a company with a record that is not closed
    outcome_label: str
    closed_at: str | None  # None: recorded as interviewed, not closed
    how_started: str
    imported: bool
    role: str | None
    note: str
    interview: DoneInterview | None


class WeekReplies(Wire):
    week_of: str  # the Monday, a New York date
    count: int


class ReplyRate(Wire):
    """Of the emails first sent this month, how many have a reply (a cohort, so the rate is never above 1)."""

    replies: int
    first_emails: int


class ChannelCalls(Wire):
    channel: Literal["inbound", "note_or_referral", "application", "cold_email", "not_recorded"]
    label: str
    week: int  # first calls dated this New York week
    all_time: int


class CallsByChannel(Wire):
    """First calls, one per company he interviewed at. The four channels always, then "Channel not recorded" (a
    company closed as interview with no record) only when there is one."""

    week_start: str  # the Monday, a New York date
    week_end: str  # the Sunday, included
    week: int
    all_time: int
    channels: list[ChannelCalls]


class DoneMetrics(Wire):
    replies_this_month: int
    replies_per_week: list[WeekReplies]  # the last 8 New York weeks, oldest first, the current week last
    reply_rate: ReplyRate
    referrals: int  # companies closed with a referral
    interviews: int  # companies he interviewed at: closed with an interview, or with an interview record
    calls: CallsByChannel


class DoneView(Wire):
    as_of: str
    companies: list[DoneCompany]
    metrics: DoneMetrics
