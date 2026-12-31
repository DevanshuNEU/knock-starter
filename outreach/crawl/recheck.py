"""One re-check after a reader change (2026-12-22, his rule: "nothing gets missed: late is fine, but everything must
come through").

A board whose last read failed under an older reader says nothing about the board: the reader that failed is gone.
Seven Teamtailor boards on their companies' own domains failed on 2026-12-21 at 07:56 UTC with "not a valid
teamtailor token", hours before the reader learned custom hosts; NetApp's Eightfold board failed on the PCSX search
before the reader learned its v2 jobs API; three Oracle boards failed on count drift before the reader learned to
allow it. Each then sat in a 24 hour error backoff behind thousands of due boards, so the new reader never read them
and they looked gone.

`READER_CHANGED` names, per careers system, when a change to its reader went live (the live checkout's merge of the
change, canonical UTC). A board is awaiting its re-check while it is active, its last read was an error and that read
is older than its reader's change. Then:

- `cadence.due_boards` makes it due at once, whatever its backoff, and lists it right after the never-read boards;
- board health (`outreach.pipeline.source_health`) leaves it out, so no Needs-you item is raised from an error the
  current reader never saw. A good read clears the board's open `board_unreadable` item (boardstate.py) as any good
  read does.

The re-check is one read: once it is written the board's last read is newer than the change, so it is an ordinary
board again, out or not by what the current reader saw. An ATS whose reader is switched off in config is never read,
so its boards are never re-checked and board health counts them as it always has. Workday is never listed here: its
data centers are in a quiet period, and a re-check is a request.

When a reader change fixes boards that failed, add a line here in the same change, with the time it goes live.
"""
from __future__ import annotations

import json
from collections.abc import Mapping

__all__ = ["READER_CHANGED", "awaiting_recheck", "recheck_sql", "changed_json"]

READER_CHANGED: Mapping[str, str] = {
    # cd8adba0 (#373): Teamtailor sites on the company's own domain (careers.onpay.com), live 2026-12-21 12:27 New York.
    "teamtailor": "2026-12-21T17:28:00Z",
    # John Deere's own careers host. Before: d693aee9 (#377), the v2 jobs API (NetApp, Netflix), 2026-12-21.
    "eightfold": "2026-12-26T23:50:00Z",
    # An outage page is no answer, and a list over 10,000 keeps its newest. Before: 93e83da5 (#385), count drift.
    "oracle_orc": "2026-12-26T23:50:00Z",
    # A closed JazzHR page says so (Atlas AI).
    "jazzhr": "2026-12-26T23:50:00Z",
    # Careers sites that moved host, and a jobs feed in place of a sitemap (Paramount, Volkswagen, Skyworks). A daily
    # reader: `daily.run.due_boards` reads this table too.
    "careers_site": "2026-12-26T23:50:00Z",
}


def changed_json(changed: Mapping[str, str] | None = None) -> str:
    """The table as JSON text, for SQL's `json_each`."""
    return json.dumps(dict(READER_CHANGED if changed is None else changed), sort_keys=True)


def recheck_sql(alias: str = "b", param: str = ":changed") -> str:
    """A SQL truth value (0 or 1) for a board row awaiting its re-check; `param` carries `changed_json()`."""
    return (f"COALESCE({alias}.last_read = 'error' AND {alias}.last_read_at < "
            f"(SELECT value FROM json_each({param}) WHERE key = {alias}.ats), 0)")


def awaiting_recheck(ats: str, last_read: str | None, last_read_at: str | None,
                     changed: Mapping[str, str] | None = None, now: str | None = None) -> bool:
    """Whether a board's last read is an error its current reader never saw (see the module docstring). With `now`, a
    change that is still ahead of it does not count yet."""
    table = READER_CHANGED if changed is None else changed
    since = table.get(ats)
    if since is not None and now is not None and since > now:
        return False
    return since is not None and last_read == "error" and last_read_at is not None and last_read_at < since
