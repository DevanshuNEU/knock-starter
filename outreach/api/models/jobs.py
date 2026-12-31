"""The job list (#156): `JobsView` for `GET /api/jobs` and the answers of Pass, Done and its undo, and Check now.

A row is the facts he checks, never a score and never a reason for its place: the list sorts by when each job was
posted (`list_at`).
"""
from typing import Literal

from pydantic import Field

from outreach.api.models.base import Wire, WireRequest
from outreach.api.models.h1b import H1bTagWire

# other: every listed role that is not software (#250); set_aside: postings at his level at a company of 10 or fewer
# people on record (2026-12-21)
JobView = Literal["your_level", "higher", "other", "set_aside"]
JobWindow = Literal["1h", "6h", "24h", "7", "30", "60", "90", "any"]
CheckNowState = Literal["started", "running", "not_live"]
CheckState = Literal["idle", "queued", "running", "done"]
JobSize = Literal["any", "small", "big", "unknown"]
JobH1b = Literal["any", "has", "none"]  # the H-1B chips (#309)


class JobRowWire(Wire):
    posting_id: int
    title: str
    url: str
    location: str
    level_tag: str  # "new grad", "early career", "SDE 1", "SDE 2" or "level not stated"
    list_at: str | None  # the time the list sorts by (UTC); null: Date unknown, listed after every dated row
    posted_at: str | None  # the board's own posting time, when it gives one Knock trusts
    first_seen_at: str  # when Knock first saw it
    seen_gap_s: int | None  # seconds since the board's last good read when Knock first saw it
    first_read: bool  # found on the board's first read (no seen gap)
    reposted_from: str | None  # a repost: when Knock first saw the posting it repeats
    company_id: int
    company_name: str
    size: int | None
    big: bool
    says_no_sponsorship: bool
    everify: bool
    yc: bool
    contacted_on: str | None  # YYYY-MM-DD, the newest day he reached it: a person contacted, or his own Done mark
    maybe_staffing: bool  # work tier 3, staffing-flagged by the LCA rules and not promoted (#257)
    for_client: bool  # the posting opens with client wording, a recruiter's (#257)
    more_roles: int  # One per company (#309): the company's other postings in this tab, same filters; else 0
    aside: str | None  # why the row is not in Your level ("Above your level", "Set aside: 10 or fewer people on
    # record"...); null in Your level and Other roles
    # The job came from freehire.me while its own board cannot be read: when freehire last saw it open. Null: any other source
    freehire_seen_at: str | None
    h1b: H1bTagWire | None = Field(None, alias="h1b")  # the H-1B list's tag (#252), null with no list; the alias, since camelCase spells it h1B


class JobCounts(Wire):
    your_level: int
    higher: int
    other: int
    set_aside: int


class JobsView(Wire):
    as_of: str
    rows: list[JobRowWire]
    total: int
    next_after: str | None
    counts: JobCounts


class ByHandCompanyWire(Wire):
    """One big company Knock cannot read politely right now (`outreach.pipeline.by_hand`)."""
    company_id: int
    name: str
    careers_url: str | None  # the careers page he opens; null while the list has none
    careers_system: str  # as the big employer list names it ("Workday wd5", "own site")
    why: str  # one plain line: why Knock is not reading it now
    last_posting_at: str | None  # UTC: when Knock last first saw a posting of the company; null: never


class ByHandView(Wire):
    as_of: str
    companies: list[ByHandCompanyWire]


class ApplyRowWire(Wire):
    """One posting on Today's Apply today list (`outreach.pipeline.apply_today`)."""
    posting_id: int
    title: str
    url: str
    company_id: int  # the survivor of any merge
    company_name: str
    list_at: str  # UTC: when it was posted
    # what list_at is: posted, the board's own time; date, a board's day only; found, Knock's first sighting
    time_kind: Literal["posted", "date", "found"]
    rank: Literal["big", "everify", "h1b", "other"]  # what put it in its place: big company, E-Verify, H-1B, the rest
    fact: str  # the one fact that ranked it, in plain words ("Big company, 12,000 people")
    # the company's E-Verify fact; None: none on record yet, so the page offers Check E-Verify (job plan step 7)
    everify: Literal["enrolled", "not_enrolled"] | None = None
    freehire_seen_at: str | None = None  # as on the job list


class ApplyTodayView(Wire):
    """Apply today: the fitting jobs of the last 48 hours, big companies first, then E-Verify or H-1B history."""
    as_of: str
    rows: list[ApplyRowWire]  # every one, in order; the page shows the first few
    applied_today: int  # postings he applied to today in New York
    target: int  # applications a day he aims for
    # false: no H-1B list is built, so H-1B history did not rank the list. The alias, since camelCase spells it h1BKnown
    h1b_known: bool = Field(alias="h1bKnown")


class EVerifyBody(WireRequest):
    """His answer after checking the public E-Verify Employer Search for a company."""
    value: Literal["enrolled", "not_enrolled"]


class EVerifyRecorded(Wire):
    """His E-Verify answer, stored on the company (the survivor of any merge). `stored` is false when that same answer
    was already his."""
    company_id: int
    value: Literal["enrolled", "not_enrolled"]
    stored: bool


class JobWriteBody(WireRequest):
    """The body of Pass, Applied, Done, Done's undo and Check now: nothing. The page's `Idempotency-Key` header is the
    write's key."""


class PassJobResult(Wire):
    posting_id: int
    company_id: int
    passed: bool  # always true: the posting is off the list, its company is not touched


class DoneResult(Wire):
    posting_id: int
    company_id: int  # the company marked: the survivor of any merge
    reached_on: str  # YYYY-MM-DD in New York, the day of the standing mark (the first one when it was already marked)
    text: str


class AppliedResult(Wire):
    posting_id: int
    company_id: int  # the survivor of any merge
    applied_on: str  # YYYY-MM-DD in New York: today, or the day of the standing application
    text: str


class ClearDoneResult(Wire):
    company_id: int  # the survivor of any merge
    cleared: bool  # false: there was no mark to take back, nothing written


class CheckNowResult(Wire):
    requested_at: str  # when the request was recorded; the one already waiting or running when state is running
    state: CheckNowState  # started: recorded and the crawl job asked to run; running: a check is already queued or
    # running, nothing recorded; not_live: recorded, but this is not the live checkout, so nothing was started


class PausedSite(Wire):
    """A site the crawler paused because it pushed back (#327): when, until when (None when it said nothing to wait
    for), and why in one word: too_many (429), refused (403), server_error (5xx), redirect, network, timeout or
    unknown."""
    ats: str
    at: str | None
    until: str | None
    reason: str


class CheckStatus(Wire):
    state: CheckState
    checked: int  # boards really read (audit D: never the skipped ones)
    skipped: int  # boards put off because their site paused
    total: int
    new: int
    started_at: str | None
    finished_at: str | None
    paused_hosts: list[str]  # hosts the check stopped reading because they said to slow down
    paused: list[PausedSite]  # the same hosts, each with when, until when and why
