"""The Outbox writes: save, the one approve, unapprove, skip and the reply kind. Each runs in the caller's
`run_write` transaction, checks the revision the page loaded, and appends one event by the owner keyed
`ctx.event_key(0)`.

Send next and Send now (#9 outreach fixes ruling, 2026-11-14) are only his clicks: approve takes one with the
approval, and `set_priority` changes it on an email already approved. Nothing else in the API writes `priority`, and
unapprove sets it back to `normal`. `urgent_at` is when he asked for Send now; from the next New York day it is
Send next (`queue.priority_on`), and Send now again stamps a new `urgent_at`.

`approve_message` is the only code in the API that moves a message to `approved` (a test pins it). It decides on
the store as it is now: `run_checks` inside the write transaction, after the caller has looked the mail server up
outside it. Any block raises `Blocked` with the fresh checks; the route stores those checks in a second short
transaction and answers 422. Warns never block.

A said-no or asked-to-stop reply kind applies the outcome writes' own reply effects (`apply_reply_effects`: the
person's no-go on every channel and every unsent message stopped). An auto-reply puts the thread back as it was
before the reply (open, bounced or closed), takes the reply off its outcome row and clears the hold it made, so
neither the hold nor the reply stop counts it.
"""
import itertools
import json
import sqlite3

from outreach.api.errors import ApiProblem
from outreach.api.idempotency import WriteCtx
from outreach.api.queries.outcomes import apply_reply_effects
from outreach.api.queries.people import day
from outreach.api.queries.sending import moment
from outreach.api.revisions import bump
from outreach.drafts.checks import StoreFacts, draft_input, email_domain, run_checks
from outreach.drafts.followups import canonical_company, company_map, resolve_company
from outreach.outcomes.correct import correct_outcome
from outreach.sending.claim import bounced_before, may_settle, settle_key, settled_at
from outreach.sending.followups import stop_planned
from outreach.sending.config import load_config
from outreach.sending.queue import priority_on
from outreach.store.writes import append_event

NOT_SAVED = "Nothing was saved."
CLAIMED = ("sending", "send_unknown", "sent")
ALREADY_OUT = "It is already being sent or was sent."
BOUNCED_BEFORE = "This address bounced before, so Knock will not send to it again."
SKIPPABLE = ("drafted", "approved", "failed")


class Blocked(Exception):
    """Approve found a block. Raised inside the write so it rolls back; the route saves `checks` and answers 422."""

    def __init__(self, message_id: int, revision: int, checks: list[dict]):
        super().__init__("blocked")
        self.message_id, self.revision, self.checks = message_id, revision, checks

    @property
    def titles(self) -> str:
        return "; ".join(c["title"] for c in self.checks if c["severity"] == "block")

    @property
    def message(self) -> str:
        return f"This draft cannot be approved: {self.titles}. Fix it, then approve again. Nothing was approved."


def _message(conn: sqlite3.Connection, message_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT m.*, t.state AS touch_state, t.first_sent_at, p.person_id, p.company_id FROM message m "
        "JOIN touch t ON t.touch_id = m.touch_id JOIN person p ON p.person_id = t.person_id "
        "WHERE m.message_id = ?", (message_id,)).fetchone()
    if row is None:
        raise ApiProblem("not_found", f"There is no email {message_id}.")
    return row


def _fresh(row: sqlite3.Row, revision: int) -> None:
    if row["revision"] != revision:
        raise ApiProblem("conflict", f"The draft changed since you loaded it. {NOT_SAVED}")


def _event(ctx: WriteCtx, row: sqlite3.Row, kind: str, detail: dict) -> None:
    append_event(ctx.conn, entity="message", entity_id=row["message_id"],
                 company_id=canonical_company(ctx.conn, row["company_id"]), kind=kind, actor="owner", at=ctx.now,
                 detail={"seq": row["seq"], **detail}, idempotency_key=ctx.event_key(0))


def checks_of(conn: sqlite3.Connection, message_id: int, banned: list, now: str,
              facts: StoreFacts | None = None) -> list[dict]:
    """The checks approve decides on. `facts` is what a run over many drafts shares (`checks.StoreFacts`)."""
    return run_checks(conn, draft_input(conn, message_id, now=now), banned=banned, now=now, facts=facts)


def _checks(ctx: WriteCtx, message_id: int, banned: list) -> list[dict]:
    return checks_of(ctx.conn, message_id, banned, ctx.now)


def mail_domain_of(conn: sqlite3.Connection, message_id: int) -> str | None:
    """The address domain approve looks up before its transaction (None when there is none to look up)."""
    row = conn.execute("SELECT p.email FROM message m JOIN touch t ON t.touch_id = m.touch_id "
                       "JOIN person p ON p.person_id = t.person_id WHERE m.message_id = ?", (message_id,)).fetchone()
    if row is None:
        raise ApiProblem("not_found", f"There is no email {message_id}.")
    return email_domain(row["email"])


def address_of(conn: sqlite3.Connection, message_id: int) -> str | None:
    """The address a message's person has now (None when they have none, or there is no such email)."""
    row = conn.execute("SELECT p.email FROM message m JOIN touch t ON t.touch_id = m.touch_id "
                       "JOIN person p ON p.person_id = t.person_id WHERE m.message_id = ?", (message_id,)).fetchone()
    return row["email"] if row is not None else None


def address_changed_since(conn: sqlite3.Connection, message_id: int, seen_at: str) -> bool:
    """Whether the address of a message's person was changed at or after `seen_at`, by the event every change of one
    leaves (the same test as migration 0038)."""
    return conn.execute(
        "SELECT 1 FROM message m JOIN touch t ON t.touch_id = m.touch_id JOIN event e ON e.entity = 'person' "
        "AND e.entity_id = t.person_id WHERE m.message_id = ? AND e.recorded_at >= ? "
        "AND (json_type(e.detail, '$.email') IS NOT NULL OR e.kind IN ('imported', 'people_cleared')) LIMIT 1",
        (message_id, seen_at)).fetchone() is not None


def approve_message(ctx: WriteCtx, message_id: int, revision: int, banned: list, *, priority: str = "normal",
                    checks: list[dict] | None = None, seen_to: str | None = None) -> int:
    """Approves a clean draft with his Send next or Send now (`priority`) and returns its touch id. Only a `drafted`
    message at its loaded revision, to an address that never bounced (`bounced_address`); any block raises
    `Blocked` (nothing written here). `checks` are this draft's when the caller has just made them on the store as this
    transaction sees it (approve all); None makes them here.

    The address goes on the row with the approval (`approved_to`), and the sender sends to that address or not at all
    (#9 audit and security fixes ruling, 2026-12-29). `seen_to` is the address he saw when he clicked: another one by
    now is refused, so an address he never saw is never approved."""
    row = _message(ctx.conn, message_id)
    _fresh(row, revision)
    if row["state"] != "drafted":
        raise ApiProblem("not_allowed", "Only a draft can be approved.")
    email = ctx.conn.execute("SELECT email FROM person WHERE person_id = ?", (row["person_id"],)).fetchone()["email"]
    if not email:
        raise ApiProblem("not_allowed", "This person has no email address. Nothing was approved.")
    if seen_to is not None and seen_to != email:
        raise ApiProblem("conflict", "This person's address changed since you loaded it. Nothing was approved.")
    if bounced_before(ctx.conn, email):  # the dead-address list, any account, any case: the sender refuses it too
        raise ApiProblem("not_allowed", f"{BOUNCED_BEFORE} Nothing was approved.")
    found = _checks(ctx, message_id, banned) if checks is None else checks
    if any(c["severity"] == "block" for c in found):
        raise Blocked(message_id, revision, found)
    cur = ctx.conn.execute(
        "UPDATE message SET state = 'approved', approved_at = ?, approved_to = ?, checks = ?, priority = ?, urgent_at = ?, "
        "updated_at = ?, revision = revision + 1 WHERE message_id = ? AND revision = ? AND state = 'drafted'",
        (ctx.now, email, json.dumps(found), priority, ctx.now if priority == "now" else None, ctx.now, message_id, revision))
    if cur.rowcount != 1:  # cannot happen inside BEGIN IMMEDIATE after the reads above; never approve on a doubt
        raise ApiProblem("conflict", f"The draft changed since you loaded it. {NOT_SAVED}")
    _event(ctx, row, "approved", {"revision": revision + 1, "priority": priority,
                                  "warns": [c["code"] for c in found if c["severity"] == "warn"]})
    return row["touch_id"]


PRIORITY_WORDS = {"normal": "the normal queue", "next": "Send next", "now": "Send now"}


def set_priority(ctx: WriteCtx, message_id: int, priority: str, revision: int) -> int:
    """His Send next, Send now or back to normal on an approved email (before the sender claims it). Returns the
    touch id. Event `priority_set` with the old and the new choice."""
    row = _message(ctx.conn, message_id)
    _fresh(row, revision)
    if row["state"] in CLAIMED:
        raise ApiProblem("not_allowed", ALREADY_OUT)
    if row["state"] != "approved":
        raise ApiProblem("not_allowed", f"Only an approved email can be sent next or now. Approve it first. {NOT_SAVED}")
    # A Send now from an earlier New York day is Send next now, so Send now again stamps today on it.
    stands = priority_on(row["priority"], row["urgent_at"], moment(ctx.now), load_config())
    if row["priority"] == priority and stands == priority:
        raise ApiProblem("not_allowed", f"It is already on {PRIORITY_WORDS[priority]}. {NOT_SAVED}")
    cur = ctx.conn.execute(
        "UPDATE message SET priority = ?, urgent_at = ?, updated_at = ?, revision = revision + 1 "
        "WHERE message_id = ? AND revision = ? AND state = 'approved'",
        (priority, ctx.now if priority == "now" else None, ctx.now, message_id, revision))
    if cur.rowcount != 1:
        raise ApiProblem("conflict", f"The email changed since you loaded it. {NOT_SAVED}")
    _event(ctx, row, "priority_set", {"revision": revision + 1, "from": row["priority"], "to": priority})
    return row["touch_id"]


def save_blocked_checks(conn: sqlite3.Connection, blocked: Blocked) -> None:
    """The second short transaction of a refused approve: the fresh checks on the message, its revision unchanged,
    and only while it is still the draft approve read."""
    conn.execute("UPDATE message SET checks = ? WHERE message_id = ? AND revision = ? AND state = 'drafted'",
                 (json.dumps(blocked.checks), blocked.message_id, blocked.revision))


def save_message(ctx: WriteCtx, message_id: int, subject: str, body: str, revision: int, banned: list) -> int:
    """His edit of a draft, with fresh checks stored. Only a draft: an approved email is unapproved first, so no edit
    goes out unchecked. The mail server is read from the cache (approve looks it up)."""
    row = _message(ctx.conn, message_id)
    _fresh(row, revision)
    if row["state"] != "drafted":
        hint = " Unapprove it first." if row["state"] == "approved" else ""
        raise ApiProblem("not_allowed", f"Only a draft can be edited.{hint} {NOT_SAVED}")
    bump(ctx.conn, "message", "message_id", message_id, revision,
         {"subject": subject, "body": body, "saved_by": "owner"}, at=ctx.now)
    found = _checks(ctx, message_id, banned)
    ctx.conn.execute("UPDATE message SET checks = ? WHERE message_id = ?", (json.dumps(found), message_id))
    _event(ctx, row, "saved", {"revision": revision + 1,
                               "blocks": [c["code"] for c in found if c["severity"] == "block"]})
    return row["touch_id"]


def unapprove_message(ctx: WriteCtx, message_id: int, revision: int) -> int:
    row = _message(ctx.conn, message_id)
    _fresh(row, revision)
    if row["state"] in CLAIMED:
        raise ApiProblem("not_allowed", ALREADY_OUT)
    if row["state"] != "approved":
        raise ApiProblem("not_allowed", f"Only an approved email can be unapproved. {NOT_SAVED}")
    bump(ctx.conn, "message", "message_id", message_id, revision,
         {"state": "drafted", "approved_at": None, "approved_to": None, "priority": "normal", "urgent_at": None}, at=ctx.now)
    _event(ctx, row, "unapproved", {"revision": revision + 1})
    return row["touch_id"]


def _unclear_check(claimed_at: str) -> dict:
    """What the draft shows after he said an earlier send of it did not go out: a warning, so approve all leaves it
    for his own look."""
    return {"code": "unclear_send", "severity": "warn", "title": "An earlier send was unclear",
            "detail": f"Knock tried to send this on {day(claimed_at)} and could not tell whether it went out. You said "
                      "it did not. Approve it again to send it.", "fix": None, "spans": []}


def settle_message(ctx: WriteCtx, message_id: int, revision: int, went_out: bool) -> int:
    """His answer about an email in doubt, after he looked in Sent (#9 audit and security fixes ruling, 2026-12-29).
    Only his click decides it, once per attempt, and nothing here sends anything.

    It went out: event `settled`; the email stays in doubt until the sender's next run records it sent, with the ids
    of the copy in Sent when it finds one (`claim.reconcile`). It did not: it goes back to drafts with no approval,
    so it goes out only if he approves it again."""
    row = _message(ctx.conn, message_id)
    _fresh(row, revision)
    if row["state"] != "send_unknown":
        raise ApiProblem("not_allowed", f"Knock knows what happened to this email. {NOT_SAVED}")
    if settled_at(ctx.conn, row["pending_rfc_id"]) is not None:
        raise ApiProblem("not_allowed", f"You already said it went out. {NOT_SAVED}")
    if not may_settle(row["claimed_at"], row["updated_at"], ctx.now):
        raise ApiProblem("not_allowed", f"Knock is still looking for it in Sent. Try again in a while. {NOT_SAVED}")
    append_event(ctx.conn, entity="message", entity_id=message_id,
                 company_id=canonical_company(ctx.conn, row["company_id"]), kind="settled", actor="owner",
                 at=ctx.now, idempotency_key=settle_key(row["pending_rfc_id"]),
                 detail={"seq": row["seq"], "went_out": went_out, "claimed_rfc_id": row["pending_rfc_id"],
                         "claimed_at": row["claimed_at"], "error": row["error"], "revision": revision + 1})
    if went_out:
        bump(ctx.conn, "message", "message_id", message_id, revision, {"error": ""}, at=ctx.now)
        return row["touch_id"]
    checks = [_unclear_check(row["claimed_at"])] + [c for c in json.loads(row["checks"]) if c["code"] != "unclear_send"]
    # An email in doubt becomes a draft only through `failed` (the store's own rule), in this one transaction.
    ctx.conn.execute("UPDATE message SET state = 'failed', pending_rfc_id = NULL, claimed_at = NULL "
                     "WHERE message_id = ? AND state = 'send_unknown'", (message_id,))
    bump(ctx.conn, "message", "message_id", message_id, revision,
         {"state": "drafted", "approved_at": None, "approved_to": None, "priority": "normal", "urgent_at": None,
          "error": "", "checks": json.dumps(checks)}, at=ctx.now)
    return row["touch_id"]


def skip_message(ctx: WriteCtx, message_id: int, revision: int) -> int:
    """Skips one email. A planned follow-up has no text, so it goes through the sender's own `stop_planned`. A first
    email skipped before anything went out closes its thread (`skipped`)."""
    row = _message(ctx.conn, message_id)
    _fresh(row, revision)
    if row["state"] in CLAIMED:
        raise ApiProblem("not_allowed", ALREADY_OUT)
    if row["state"] == "planned":
        stop_planned(ctx.conn, message_id, reason="skipped", now=ctx.now, actor="owner")
        return row["touch_id"]
    if row["state"] not in SKIPPABLE:
        raise ApiProblem("not_allowed", f"It is already skipped. {NOT_SAVED}")
    bump(ctx.conn, "message", "message_id", message_id, revision,
         {"state": "skipped", "priority": "normal", "urgent_at": None}, at=ctx.now)
    _event(ctx, row, "skipped", {"revision": revision + 1})
    if row["seq"] == 0 and row["touch_state"] == "open" and row["first_sent_at"] is None:
        ctx.conn.execute("UPDATE touch SET state = 'closed', close_reason = 'skipped', closed_at = ?, updated_at = ?, "
                         "revision = revision + 1 WHERE touch_id = ? AND state = 'open'",
                         (ctx.now, ctx.now, row["touch_id"]))
        append_event(ctx.conn, entity="touch", entity_id=row["touch_id"],
                     company_id=canonical_company(ctx.conn, row["company_id"]), kind="closed", actor="owner",
                     at=ctx.now, detail={"reason": "skipped"}, idempotency_key=ctx.event_key(1))
    return row["touch_id"]


def hold_again(ctx: WriteCtx, survivor: int, touch_id: int, key: str) -> None:
    """An auto-reply re-marked as a person's reply holds the company, as the sender's own reply does: the thread
    holds the survivor when no company of its merged family holds yet."""
    companies = company_map(ctx.conn)
    if any(row["held_by_touch"] is not None for cid, row in companies.items()
           if resolve_company(companies, cid)[-1] == survivor):
        return
    ctx.conn.execute("UPDATE company SET held_by_touch = ?, held_at = ?, revision = revision + 1 WHERE company_id = ?",
                     (touch_id, ctx.now, survivor))
    append_event(ctx.conn, entity="company", entity_id=survivor, company_id=survivor, kind="held", actor="owner",
                 at=ctx.now, idempotency_key=key, detail={"touch_id": touch_id})


def state_before_reply(conn: sqlite3.Connection, touch: sqlite3.Row) -> str:
    """The state a thread had before the reply an auto-reply turned out to be: the sender's own `was` on its newest
    `replied` event, else bounced when it bounced, closed when it was closed, else open. A bounced or closed thread
    stays finished, so the queue still stops it (`touch_done`)."""
    row = conn.execute("SELECT json_extract(detail, '$.was') FROM event WHERE entity = 'touch' AND entity_id = ? "
                       "AND kind = 'replied' ORDER BY event_id DESC LIMIT 1", (touch["touch_id"],)).fetchone()
    was = row[0] if row is not None else None
    if was == "bounced" and touch["bounced_at"] is not None:
        return "bounced"
    if was == "closed" and touch["closed_at"] is not None and touch["close_reason"] is not None:
        return "closed"
    if was == "open":
        return "open"
    if touch["bounced_at"] is not None:
        return "bounced"
    if touch["closed_at"] is not None and touch["close_reason"] is not None:
        return "closed"
    return "open"


def set_reply_kind(ctx: WriteCtx, touch_id: int, kind: str, revision: int) -> int:
    conn = ctx.conn
    touch = conn.execute("SELECT t.*, p.company_id FROM touch t JOIN person p ON p.person_id = t.person_id "
                         "WHERE t.touch_id = ?", (touch_id,)).fetchone()
    if touch is None:
        raise ApiProblem("not_found", f"There is no email thread {touch_id}.")
    if touch["replied_at"] is None:
        raise ApiProblem("not_allowed", f"This email has no reply to sort. {NOT_SAVED}")
    if touch["revision"] != revision:
        raise ApiProblem("conflict", f"The reply changed since you loaded it. {NOT_SAVED}")
    if touch["reply_kind"] == kind:
        raise ApiProblem("not_allowed", f"This reply is already marked {kind.replace('_', ' ')}. {NOT_SAVED}")
    survivor = canonical_company(conn, touch["company_id"])
    keys = (ctx.event_key(n) for n in itertools.count(1))
    outcome = conn.execute("SELECT * FROM outreach_touch WHERE email_touch_id = ? AND undone_at IS NULL",
                           (touch_id,)).fetchone()
    if kind == "auto_reply":
        bump(conn, "touch", "touch_id", touch_id, revision,
             {"state": state_before_reply(conn, touch), "reply_kind": "auto_reply"}, at=ctx.now)
        if outcome is not None and outcome["replied_at"] is not None:  # an out-of-office is not an outcome
            correct_outcome(conn, outcome["touch_id"], "replied", at=None, reply_kind=None,
                            revision=outcome["revision"], now=ctx.now)
        conn.execute("UPDATE company SET held_by_touch = NULL, held_at = NULL, revision = revision + 1 "
                     "WHERE held_by_touch = ?", (touch_id,))
    else:
        counted = touch["reply_kind"] != "auto_reply"  # the reply already holds the company and stops the person
        bump(conn, "touch", "touch_id", touch_id, revision, {"state": "replied", "reply_kind": kind}, at=ctx.now)
        if outcome is not None and outcome["replied_at"] is not None:
            # Only the kind changes, so no new reply is recorded: a hold he released stays released.
            conn.execute("UPDATE outreach_touch SET reply_kind = ?, revision = revision + 1 WHERE touch_id = ?",
                         (kind, outcome["touch_id"]))
            append_event(conn, entity="outreach_touch", entity_id=outcome["touch_id"], company_id=survivor,
                         kind="reply_kind_set", actor="owner", at=ctx.now, idempotency_key=next(keys),
                         detail={"from": outcome["reply_kind"], "to": kind})
        elif outcome is not None:  # the auto-reply had taken the reply back: it is a reply again
            correct_outcome(conn, outcome["touch_id"], "replied", at=max(touch["replied_at"], outcome["sent_at"]),
                            reply_kind=kind, revision=outcome["revision"], now=ctx.now)
        if not counted:
            hold_again(ctx, survivor, touch_id, next(keys))
        apply_reply_effects(conn, {"person_id": touch["person_id"], "company_id": survivor, "touch_id": touch_id},
                            kind, now=ctx.now, keys=keys)
    append_event(conn, entity="touch", entity_id=touch_id, company_id=survivor, kind="reply_kind_set",
                 actor="owner", at=ctx.now, idempotency_key=ctx.event_key(0),
                 detail={"from": touch["reply_kind"], "to": kind,
                         "text": f"Reply marked {kind.replace('_', ' ')}"})
    return touch_id
