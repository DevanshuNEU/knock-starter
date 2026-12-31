"""The health view: what ran, what is queued, and whether the sender is going."""
from typing import Literal

from outreach.api.models.base import Wire

# Every name `job_run.job` allows (a test pins this list to the CHECK).
JobKind = Literal[
    "install", "rebuild", "crawl", "daily_list", "sender", "import", "discover", "resolve", "find_boards",
    "read_boards", "watch_pages", "read_postings", "rank", "plan", "prepare",
]
JobStatus = Literal["running", "ok", "partial", "failed"]
SenderState = Literal["running", "paused_by_you", "paused_hard_block", "outside_window", "weekend", "signed_out"]


class JobCount(Wire):
    label: str
    value: int


class JobRunSummary(Wire):
    job: JobKind
    started_at: str
    finished_at: str | None
    status: JobStatus
    error: str
    counts: list[JobCount]
    expected_next_at: str | None
    late: bool


class ReadQueueStatus(Wire):
    queued: int
    leased: int
    lease_expired: int
    done: int
    refused: int
    oldest_queued_age_hours: float | None
    last_night: JobRunSummary | None


class SenderSummary(Wire):
    state: SenderState
    sent_today: int
    limit_today: int


class HealthStore(Wire):
    version: int
    ruleset_version: str | None


class HealthBoards(Wire):
    active: int
    due_now: int
    erroring: int


class FailedBoard(Wire):
    company_id: int
    company: str


class BoardSite(Wire):
    """One job site (the board's ATS) where most boards read in the window failed their latest read."""
    host: str
    failed: int
    total: int
    boards: list[FailedBoard]


SourceKind = Literal["refused", "stopped", "dead", "unreadable", "off", "paused"]
SourceNext = Literal["daily", "retry_days", "off_until_answers", "off", "new_address", "reader_fix", "test", "read_again",
                     "vendor_back"]


class OutSource(Wire):
    """One job source out for more than a day (`outreach.pipeline.source_health`): what failed, since when, what it
    cost and what happens next. A `paused` one is not failing: Knock planned the pause (`until` is when it ends,
    null while its test runs), or its owner took it down (`vendor_back`, `until` the earliest day it is back; an `off`
    one keeps that day once it has passed). `next_try_at` is when Knock asks a failing one again, the answer's own time
    when a try is due, null when none is planned."""
    kind: SourceKind
    ats: str
    site: str
    next: SourceNext
    boards: int
    out_since: str  # the oldest board's last good read, else when its errors began
    failing_since: str  # the oldest board's error streak start: failing every read since then
    fitting_per_month: int
    until: str | None
    next_try_at: str | None
    companies: list[FailedBoard]


class OffSource(Wire):
    """A reader switched off on purpose, with the reason in config, or a site whose robots.txt keeps Knock out."""
    site: str
    reason: str
    boards: int


GateState = Literal["closed", "canary", "open", "shut", "given_up"]


class WorkdayGate(Wire):
    """One gated Workday data center (job plan step 3, `outreach.crawl.sweep`): read by the canary and the weekly sweep
    only. `state` closed (the switch is off or the canary has not started: `until` is when it starts, null while the
    switch is off), canary (`good_days` of `canary_days` good so far), open, shut (until `until`) or given_up. `boards`
    and `tier_a` count its boards and those with a fitting job lately; `requests_week` what the canary and sweep sent it
    in the last 7 days; `last_good` whether its last answer was good (null before any). The times are the sweep's own
    (`gate_times`): `next_at` its next request, `jobs_at` the canary's next list page (the first read that can bring new
    jobs), `opens_at` the earliest it can open, `gives_up_at` when Knock stops asking for good because no try is left."""
    dc: str
    state: GateState
    good_days: int
    canary_days: int
    until: str | None
    boards: int
    tier_a: int
    requests_week: int
    last_at: str | None
    last_good: bool | None
    next_at: str | None
    jobs_at: str | None
    opens_at: str | None
    gives_up_at: str | None


class ComebackTest(Wire):
    """The daily test that turns a careers system back on after its owner took it down (`outreach.crawl.comeback`).
    `state` waiting (no try yet), failed (the last try did) or passed (its boards come back by `back_by`). `next_at` is
    the next try, null once passed; `names` the companies whose sites are asked, `failed` those that gave no job list."""
    ats: str
    state: Literal["waiting", "failed", "passed"]
    next_at: str | None
    last_at: str | None
    names: list[str]
    failed: list[str]
    back_by: str | None


class JobSourcesView(Wire):
    as_of: str
    window_days: int
    failing: list[OutSource]
    off: list[OffSource]
    gates: list[WorkdayGate]
    comebacks: list[ComebackTest]


class HealthWatchedPages(Wire):
    total: int
    changed_last_7_days: int


class HealthView(Wire):
    as_of: str
    store: HealthStore
    jobs: list[JobRunSummary]
    read_queue: ReadQueueStatus
    boards: HealthBoards
    watched_pages: HealthWatchedPages
    sender: SenderSummary
