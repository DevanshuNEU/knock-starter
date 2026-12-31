"""The pre-claim check: the approve checks run again on the store as it is now, right before every claim (#14).

The sender calls `outreach.drafts.checks.run_checks`, the same function the API runs when the owner approves, so
there is one copy of the rules. Between his click and the send a colleague's draft can be saved, a no-go added or
a mail server lookup cached as missing; any `block` found then moves the message back to `drafted` for his review,
with the fresh checks stored (so the reason shows) and a `send_blocked` event. It is never sent as it stands.

Warnings never stop a send. The mail server comes from the `mx_check` cache only (the sender makes no DNS call):
a missing or stale row is `unknown`, which only warns.

A banned phrases list that cannot be read blocks every claim (fail closed), but that is not the draft's fault, so
the message stays `approved`, untouched, and goes out once the list is fixed.

One block is the sender's own, on top of the approve checks: an address on the dead-address list (`bounced_address`:
it bounced before, from any account, on any person record, in any case) is `bounced_address`, listed first, and is
never sent to again (#9 multi-sender ruling, 2026-11-12).

The approved address is locked (#9 audit and security fixes ruling, 2026-12-29). An approval keeps the address it was
given for (`message.approved_to`); when the person's address is another one now, or gone, the email goes back to drafts
with that reason, whoever changed it. Every run does this for all approved emails (`return_changed`), so he sees it at
once, `precheck` does it again for the one about to go, and the claim compares once more in its own transaction.
"""
import json
import re
import sqlite3
from collections.abc import Sequence

from outreach.drafts.checks import draft_input, run_checks
from outreach.drafts.followups import canonical_company
from outreach.sending.claim import bounced_before
from outreach.sending.queue import Queued
from outreach.store.atomic import atomic
from outreach.store.timefmt import iso_utc
from outreach.store.writes import append_event

__all__ = ["LIST_MISSING", "BOUNCED", "ADDRESS_CHANGED", "precheck", "return_changed"]

# The one block that is about the sender's own inputs, not the draft.
LIST_MISSING = "banned_list_missing"
# An address that bounced before.
BOUNCED = "bounced_address"
# An address that is not the one he approved.
ADDRESS_CHANGED = "address_changed"


def _bounced(conn: sqlite3.Connection, message_id: int) -> dict | None:
    """The `bounced_address` block when the message's address is on the dead-address list, else None."""
    row = conn.execute("SELECT p.email FROM message m JOIN touch t ON t.touch_id = m.touch_id "
                       "JOIN person p ON p.person_id = t.person_id WHERE m.message_id = ?", (message_id,)).fetchone()
    address = row["email"] if row is not None else None
    if not bounced_before(conn, address):
        return None
    return {"code": BOUNCED, "severity": "block", "title": "Address bounced before",
            "detail": f"Mail to {address.strip()} bounced before, so nothing is sent to it again. Find another "
                      "address for this person, or reach them on LinkedIn.",
            "fix": None, "spans": []}


_CHANGED = ("SELECT m.message_id, m.seq, m.approved_to, m.checks, p.email, p.company_id FROM message m "
            "JOIN touch t ON t.touch_id = m.touch_id JOIN person p ON p.person_id = t.person_id "
            "WHERE m.state = 'approved' AND (m.approved_to IS NULL OR m.approved_to IS NOT p.email)")


def _changed_check(row: sqlite3.Row) -> dict:
    """The reason as the draft shows it. A warning, not a block: his next approval is for the address shown then."""
    was = f"for {row['approved_to']}" if row["approved_to"] else "before Knock kept the address with it"
    if row["email"]:
        what, then = "Their address changed after that", "Check the address above, then approve it again."
    else:
        what, then = "Their address was removed after that", "Without an address it cannot go out."
    return {"code": ADDRESS_CHANGED, "severity": "warn", "title": "Address changed after you approved",
            "detail": f"You approved this email {was}. {what}, so it did not go out. {then}", "fix": None, "spans": []}


def _return(conn: sqlite3.Connection, message_id: int, seq: int, company_id: int, *, checks: list[dict],
            codes: list[str], stamp: str, extra: dict | None = None) -> None:
    """`approved -> drafted` with `checks`, and event `send_blocked` naming `codes`. His Send next or Send now and the
    approved address go with the approval: approving it again is a new click with its own choice."""
    cur = conn.execute(
        "UPDATE message SET state = 'drafted', checks = ?, approved_to = NULL, priority = 'normal', urgent_at = NULL, "
        "updated_at = ?, revision = revision + 1 WHERE message_id = ? AND state = 'approved' RETURNING revision",
        (json.dumps(checks), stamp, message_id))
    revision = cur.fetchone()[0]
    append_event(conn, entity="message", entity_id=message_id, company_id=company_id, kind="send_blocked",
                 actor="sender", at=stamp, idempotency_key=f"send_blocked:{message_id}:{revision}",
                 detail={"codes": codes, "seq": seq, "revision": revision, **(extra or {})})


def _return_changed(conn: sqlite3.Connection, row: sqlite3.Row, stamp: str) -> dict:
    found = _changed_check(row)
    kept = [c for c in json.loads(row["checks"]) if c.get("code") != ADDRESS_CHANGED]
    _return(conn, row["message_id"], row["seq"], canonical_company(conn, row["company_id"]), checks=[found, *kept],
            codes=[ADDRESS_CHANGED], stamp=stamp, extra={"approved_to": row["approved_to"]})
    return found


def return_changed(conn: sqlite3.Connection, *, now: str) -> int:
    """Every approved email whose person has another address now, or none, back to drafts. Runs in one transaction (a
    savepoint inside the caller's). Returns how many."""
    stamp = iso_utc(now)
    with atomic(conn, "return_changed"):
        rows = conn.execute(_CHANGED).fetchall()
        for row in rows:
            _return_changed(conn, row, stamp)
    return len(rows)


def precheck(conn: sqlite3.Connection, q: Queued, *, now: str,
             banned: Sequence[tuple[str, re.Pattern]]) -> list[dict] | None:
    """Run the approve checks on `q` as stored now. Returns the blocks found, or None when it may be claimed.

    One transaction (a savepoint inside the caller's), so the checks and the move read the same data. On a block
    the message moves `approved -> drafted` with `checks` set to the fresh list, its priority back to `normal`,
    `updated_at` `now`, revision on by one, and event `send_blocked` naming the codes. When the only block is `banned_list_missing` (the list that
    `load_banned` returned is empty) nothing is written and the blocks are returned: no claim, approval kept. A
    message that is no longer `approved` returns None and is left to the claim, which then changes nothing."""
    stamp = iso_utc(now)
    with atomic(conn, "precheck"):
        row = conn.execute("SELECT state FROM message WHERE message_id = ?", (q.message_id,)).fetchone()
        if row is None or row["state"] != "approved":
            return None
        changed = conn.execute(f"{_CHANGED} AND m.message_id = ?", (q.message_id,)).fetchone()
        if changed is not None:
            return [{**_return_changed(conn, changed, stamp), "severity": "block"}]
        found = run_checks(conn, draft_input(conn, q.message_id, now=stamp), banned=banned, now=stamp)
        bounced = _bounced(conn, q.message_id)
        if bounced is not None:
            found = [bounced, *found]
        blocks = [c for c in found if c["severity"] == "block"]
        if not blocks:
            return None
        if all(b["code"] == LIST_MISSING for b in blocks):
            return blocks
        _return(conn, q.message_id, q.seq, q.company_id, checks=found, codes=[b["code"] for b in blocks], stamp=stamp)
    return blocks
