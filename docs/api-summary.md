# Knock's summary: `GET /api/summary`

One read of Knock's own numbers for tools outside the web app (such as the MCP tool `knock_status`, which passes it on unchanged under `summary`). Every number comes from the view that shows it, so the summary never disagrees with a page. It writes nothing. It is a heavy view (`outreach/api/views.py`), so a repeat read inside `cache_seconds` reuses the held answer.

Field names are snake_case, unlike the rest of the API (camelCase): this shape is a contract other tools read. `schema` is the shape's version. Any change to a field's name, type or meaning bumps it; a tool that reads the summary checks it first.

Times are canonical UTC text (`YYYY-MM-DDTHH:MM:SSZ`); dates are New York dates (`YYYY-MM-DD`).

## Shape (schema 1)

```json
{
  "schema": 1,
  "as_of": "2026-12-19T15:00:00Z",
  "replies_waiting": {
    "count": 1,
    "items": [{"company": "Acme", "replied_at": "2026-12-18T14:02:11Z"}]
  },
  "needs_you": {"count": 48, "oldest_created_at": "2026-11-20T09:00:00Z"},
  "outbox": {"drafted": 40, "approved": 12, "oldest_approved_age_days": 2,
             "held": {"emails": 11, "companies": 1}, "parked": {"emails": 25, "companies": 4}},
  "this_week": {
    "timezone": "America/New_York",
    "week_start": "2026-12-14",
    "week_end": "2026-12-20",
    "from_utc": "2026-12-14T05:00:00Z",
    "to_utc": "2026-12-21T05:00:00Z",
    "first_emails_sent": 60,
    "replies": 3,
    "bounces": 1
  },
  "interviewing": {
    "count": 1,
    "companies": [{"company": "Acme", "closed_at": "2026-12-10T16:00:00Z", "round": "Onsite", "next_on": "2026-12-22"}],
    "open_questions": 0,
    "new_calls": 1,
    "call_changes": 0
  },
  "jobs": {
    "failed_14d": 2,
    "stuck": 0,
    "runs": [
      {"job": "sender", "status": "ok", "started_at": "2026-12-19T14:58:00Z", "finished_at": "2026-12-19T14:58:09Z",
       "error": "", "late": false, "failed_14d": 1, "stuck": 0}
    ]
  }
}
```

| Field | Type | Meaning |
|---|---|---|
| `schema` | int | The shape's version, 1 |
| `as_of` | string (UTC) | When the numbers were read |
| `replies_waiting.count` | int | Replies waiting for the owner: the Replies waiting list (`replies.replies_waiting`, `own_mail.WAITING_SQL`: openable thread with a stored human reply, still unsorted, not answered since the person last wrote). Same as the sidebar's count |
| `replies_waiting.items[]` | `{company: string, replied_at: string}` | Each waiting reply, newest first: the company (as its survivor after merges) and the latest reply's time |
| `needs_you.count` | int | The items that truly need the owner, the red count on the Needs you page and the sidebar badge (`needs_you.open_rows`): an item that holds up an email, a pick the owner flagged, or Claude's no-go suggestion for a person (`review.kinds.needs_him`). Notes from Knock and data gaps are not in it. Before 2026-12-20 it counted every item the page listed, notes included; it was narrowed under the same schema 1 so other tools show the red count with no change on its side |
| `needs_you.oldest_created_at` | string (UTC) or null | When the oldest of those items opened; null when there are none |
| `outbox.drafted` | int | The Outbox's To review group (drafts waiting for the owner's click) |
| `outbox.approved` | int | The Outbox's Approved group: approved, not sent yet (sending, checking, paused and closed are not in it) |
| `outbox.oldest_approved_age_days` | int or null | Whole days since the oldest of those was approved; null when there are none |
| `outbox.held` | `{emails: int, companies: int}` | Approved emails a reply holds at a company where something new waits on the owner (a reply waiting, or a message in a sorted thread after the owner last answered or sorted it): these are on the owner's list. Added 2026-12-21 under schema 1 (the hold zone, `api/queries/holds.py`, the same rule as `GET /api/holds`) |
| `outbox.parked` | `{emails: int, companies: int}` | Approved emails a reply holds at a company with nothing new since the owner answered or sorted the reply: parked, off the owner's list, back in `held` when anyone there writes again. **Another tool reads `outbox.parked.emails` (and `.companies`) for the parked count, and `outbox.held.emails` for held emails that wait on the owner.** `outbox.approved` keeps its meaning (the Outbox's Approved group, parked and held included), so it is not a count of things waiting on the owner. Added 2026-12-21 under schema 1 |
| `this_week.timezone` | string | Always `America/New_York` |
| `this_week.week_start`, `week_end` | string (date) | Monday and Sunday of the New York week that holds `as_of`, both included (the Done page's week) |
| `this_week.from_utc`, `to_utc` | string (UTC) | The same window as moments: from is included, to (the next Monday's midnight) is not |
| `this_week.first_emails_sent` | int | Threads whose first email went out in the window (`touch.first_sent_at`, as the Done page's reply rate counts first emails) |
| `this_week.replies` | int | Replies in the window on any channel, an out-of-office left out (`done.reply_times`, the Done page's replies per week) |
| `this_week.bounces` | int | Threads that bounced in the window (`touch.bounced_at`) |
| `interviewing.count` | int | Companies the owner interviewed at, each surviving company once (the Done page's Interviews count, `interviews.records`): closed as interview, or with a row in the owner's interview record (migration 0027, from the owner's outcomes file). Before 2026-12-21 it counted only companies closed as interview, so unmerged duplicates counted twice and recorded companies the owner never closed were missing; it changed under the same schema 1 |
| `interviewing.companies[]` | `{company: string, closed_at: string, round: string or null, next_on: YYYY-MM-DD or null}` | Those companies, newest first. `closed_at` is the close; for a company only the owner's interview record counts (never closed), it is when that record was written, so it is always a string. `next_on` is the saved answer's next date, else (since 2026-12-21, same schema) the company's next call from today on: a call the owner kept from the owner's mail, or the owner's record's first call date |
| `interviewing.new_calls` | int | Calls Knock read from the owner's mail that wait for the owner's Keep or Not a call on Today (migration 0030). Added 2026-12-21 under schema 1 |
| `interviewing.call_changes` | int | Calls Knock holds that the owner's mail says were cancelled or moved, waiting for the owner's Keep or Not right on Today (migration 0032). The owner's Keep clears or moves the date, so `next_on` follows. Added 2026-12-22 under schema 1 |
| `interviewing.open_questions` | int | Interviewing questions the Jobs page still asks the owner (#349): a mock folder the owner has not answered, or a yes waiting for its round and date |
| `jobs.failed_14d` | int | Real failures in the last 14 days, every job (see below) |
| `jobs.stuck` | int | Runs still `running` past their job's bound, every job |
| `jobs.runs[]` | object | The newest run of each job that has run (`jobs.last_runs`), newest first |
| `jobs.runs[].job` | string | The `job_run.job` name (`sender`, `read_boards`, `read_postings`, ...) |
| `jobs.runs[].status` | string | `running`, `ok`, `partial` or `failed` |
| `jobs.runs[].started_at` | string (UTC) | When that run started |
| `jobs.runs[].finished_at` | string (UTC) or null | When it ended; null while running |
| `jobs.runs[].error` | string | Its error line; empty when there is none |
| `jobs.runs[].late` | bool | A scheduled job whose next run is overdue past its grace (the Jobs health view's rule) |
| `jobs.runs[].failed_14d` | int | This job's real failures in the last 14 days |
| `jobs.runs[].stuck` | int | This job's runs still `running` past its bound |

## Real failures and stuck runs

A real failure is a `failed` run. These are not failures, so they end `partial`:

- a sender tick another writer locked out of the store ("the store is locked by another writer, so this tick stopped; the next one retries"): the next tick retries;
- a reader night, or a first-email or follow-up drafter run, stopped by the shared Claude limit ("Claude limit reached; the rest stays queued for the next run"): a call that exits 1 having never reached the model (zero API time, zero cost, zero tokens), or one whose error names the limit. The rest stays queued for the next run;
- a sources run-due step that left rows for the next run.

Runs of the first two kinds written `failed` before this change are left out of `failed_14d` by their error text. The two drafters write no `job_run` row, so they never appear under `jobs`.

A run is stuck when it is still `running` longer than its job's bound (`run_bound_s` in `outreach/store/writes.py`): 1 hour for `sender`, 6 hours for `read_boards` and `watch_pages`, 20 hours for `read_postings`, 12 hours for every other job. The next start of the same job closes such a run `failed` with "stopped without finishing (process ended)" (a killed process, or the Mac shut down), which counts as a real failure.

## Exit codes launchd sees

`python -m outreach.reader night`, `python -m outreach.first_drafter run`, `python -m outreach.followup_drafter run` and `python -m outreach.sources run-due` exit 0 on a limit or a partial run and 1 only on a real failure, so launchd shows a job as failed only when it failed.

## Interview details

The latest yes per company supplies both fields. Missing or skipped values are null.
`GET /api/interviews/details` lists all yes answers with companyId, folder, round and nextOn.
`GET /api/interviews/prep/{slug}` lists relative file names (`name`) and UTC modification times
(`modifiedAt`) under that configured company folder, including sessions. Hidden files and links
are skipped. A missing folder returns 404. Neither read writes to the store or opens file contents.

## Today's other reads and the old-import clear

Today (the main screen at `/`) reads the Outbox, Done, Needs you, the imported replies and the last runs, plus two
reads of its own:

- `GET /api/health/job-sources` (job plan step 8, 2026-12-22) is what the Broken card shows: every job source out for
  more than a day (`outreach/pipeline/source_health.py`), each with its `kind` (`refused`: a site answering 401, 403 or
  429, a Workday board keyed by its data center; `stopped`: no answer; `dead`: the board address is gone; `unreadable`:
  an answer Knock cannot read; `off`: a reader switched off while its boards were failing, such as iCIMS;
  `paused`: on hold until a date, so not failing: a pause Knock planned for Workday, or a system its owner took down,
  `next` `vendor_back`), `until` (when that ends, null while a test runs; an `off` source keeps its owner's day once
  it has passed; null for every other kind), `nextTryAt` (when the crawler asks a failing source again, the answer's own
  time when a try is due, null when none is planned), its
  `site`, the boards and companies it holds up, `outSince` (the oldest board's last good read, else when its errors
  began), `failingSince` (since when the oldest board has failed every read: a board read weekly whose read failed
  today has an old `outSince` and a new `failingSince`), `fittingPerMonth` (the fitting postings those boards listed in the `windowDays`, 30, days before they went
  out) and `next` (what Knock does next: `daily`, `retry_days`, `off_until_answers`, `off`, `new_address`,
  `reader_fix`, `test`, `read_again`, `vendor_back`). A lone failure to answer on a board the crawler reads, and a board awaiting its re-check after a
  reader change, are not out yet. `off` lists the readers switched off on purpose (a reason in config, no failing boards) and
  the sites whose robots.txt says no, with their reason and board count. `gates` gives each Workday data center in the
  slow test its state and the sweep's own times (`nextAt`, `jobsAt`, `opensAt`, `givesUpAt`), which the card counts down
  to. It writes nothing and is a heavy view.
- `GET /api/health/board-sites` lists the failing job sites. Today no longer reads it (job-sources replaced it on
  2026-12-22); it stays, unchanged, for any other reader. A site (a board's ATS) fails when more than half of its
  active boards read in the last 48 hours failed their latest read; each site lists those boards with their company,
  worst site first. It writes nothing.
- `GET /api/interviews/details` and `GET /api/interviews/prep/{slug}` (above) give each interview's date and prep files.

`POST /api/imported-replies/{touch_id}` with `kind: "clear"` is the owner's Clear on Today for an old imported reply that has no
email in Knock. It records an `import_cleared` event (company, contact, reply time) and the reply leaves the list; no
outcome is set and no hold changes. A stale revision is a conflict.

Add date on Today uses `POST /api/interviews/details`: a yes whose date was skipped may get a date once, keeping its
round, and a company closed as Interviewing on Done whose prep folder matches it alone gets its folder's yes first.

## Calls from the owner's mail and the hold zone (2026-12-21)

`GET /api/interviews/calls` lists the calls Knock read from the owner's mail (`interviews/calls.py`, migration 0030): `new`
(waiting for the owner's Keep or Not a call, soonest first) and `ahead` (kept calls from today on). Each row carries the
company, the call's time (`callAt`, UTC, and `when`, "Mon Dec 28 11:30am" in New York), the proposed channel and stage
and the kind of mail it came from. `POST /api/interviews/calls/{call_id}` with `{action: "keep" | "dismiss", revision}`
is the owner's click: Keep writes the owner's interview record (a new one, a first call stage moved past the first call, or a missing
first call date filled in); Not a call puts it away. A stale revision or a second click is a conflict.

`GET /api/holds` splits the approved emails a reply holds into `parked` and `back`, each `{emails, companies: [{companyId,
name, emails}]}`, by the rule under `outbox.parked` above. Neither read writes.
