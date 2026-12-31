"""Follow-ups for the resting account's threads (#9 ruling 2026-11-26).

Migration 0018 skipped every unsent follow-up on a thread of an account that does not send (`knockfakerest`), and
those touches closed `no_reply` with no follow-up. A follow-up cannot reply into a thread that lives in a mailbox that
no longer sends, so `reopen_resting` gives each of them one follow-up that goes out as a **new email in a new
thread**, from the account its company is routed to: the company's pin when that account sends, else its lane's
account (sponsor lane: the school account; every other company: `knockfakemain9`). The company is never sent to
from a different account than its pin, and a company whose lane cannot be decided (no H-1B list on disk) is left
alone and named in the report.

For each touch it reopens, in one transaction: the 0018 `skipped` follow-up row is deleted (a skipped row keeps its
`(touch, seq)` slot, and a skipped message never goes back to `planned`), the touch is `open` again on the target
account with `rehomed_at` set, one `planned` follow-up with `new_thread = 1` and a staggered `due_on` is inserted,
the company is pinned to the account, and the touch gets a `reopened` event holding the old account and thread. The
first email stays what it was: its Message-ID, its sent time and its account in history. A reply on the old thread
still matches by Message-ID (`inbound.match_by_reply_headers`), and `bounce_rate_last_100` leaves rehomed touches out
of the new account's rate.

Who is left out: a person or company with a stop (no-go, reply, hold, closed, removed, paused), an address that
bounced before, a touch whose follow-up he skipped himself, one a stop ended (`skipped_by_sender`, `followup_lapsed`
on the touch), one that already had a follow-up go out, and a touch that is not the sender's own.
"""
import sqlite3
from dataclasses import dataclass, field
from datetime import date

from outreach.drafts.followups import (canonical_company, company_map, held_survivors, no_go_sets, replied_people,
                                       resolve_company)
from outreach.h1b.lookup import has_list
from outreach.sending import accounts
from outreach.sending import calendar as cal
from outreach.sending.claim import bounced_before
from outreach.sending.config import SendConfig
from outreach.sending.followups import _plan_one
from outreach.store.atomic import atomic
from outreach.store.timefmt import iso_utc
from outreach.store.writes import append_event

__all__ = ["DEFAULT_PER_DAY", "Reopened", "RehomeReport", "reopen_resting"]

# Follow-ups due per account per business day. The drafter drafts what is due by the next business day and he
# approves each one, so this is also his daily reading, and every one counts toward the account's day.
DEFAULT_PER_DAY = 15

_RULE_CHANGED = "rule_changed"


@dataclass(frozen=True)
class Reopened:
    touch_id: int
    person_id: int
    company_id: int
    from_account_id: int
    to_account_id: int
    lane: str
    due_on: str


@dataclass
class RehomeReport:
    dry_run: bool
    reopened: list[Reopened] = field(default_factory=list)
    skipped: list[tuple[int, str]] = field(default_factory=list)  # (touch_id, reason)

    def by_account(self) -> dict[int, int]:
        out: dict[int, int] = {}
        for r in self.reopened:
            out[r.to_account_id] = out.get(r.to_account_id, 0) + 1
        return out

    def skipped_by_reason(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for _, reason in self.skipped:
            out[reason] = out.get(reason, 0) + 1
        return out


def _candidates(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Closed `no_reply` touches of the sender's own, with a first email out and nothing queued or sent after it."""
    return conn.execute(
        "SELECT t.touch_id, t.person_id, t.account_id, t.gmail_thread_id, t.first_sent_at, p.company_id, p.email "
        "FROM touch t JOIN person p ON p.person_id = t.person_id "
        "WHERE t.state = 'closed' AND t.close_reason = 'no_reply' AND t.origin = 'sender' "
        "AND t.first_sent_at IS NOT NULL AND ifnull(t.gmail_thread_id, '') <> '' AND t.rehomed_at IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM message m WHERE m.touch_id = t.touch_id AND m.seq >= 1 AND m.state IN "
        "('planned', 'drafted', 'approved', 'sending', 'send_unknown', 'sent', 'failed')) "
        "ORDER BY t.first_sent_at, t.touch_id").fetchall()


def _skipped_by_rule(conn: sqlite3.Connection, touch_id: int) -> tuple[bool, int | None]:
    """(ok, message_id of the skipped follow-up to delete). The follow-up is either absent (no stop on the touch
    explains that) or the row migration 0018 skipped; one he skipped himself, or one a stop ended, is not ok."""
    row = conn.execute("SELECT message_id, state FROM message WHERE touch_id = ? AND seq = 1", (touch_id,)).fetchone()
    if row is None:
        stopped = conn.execute("SELECT 1 FROM event WHERE entity = 'touch' AND entity_id = ? "
                               "AND kind IN ('skipped_by_sender', 'followup_lapsed') LIMIT 1", (touch_id,)).fetchone()
        return stopped is None, None
    if row["state"] != "skipped":
        return False, None
    by_rule = conn.execute(
        "SELECT 1 FROM event WHERE entity = 'message' AND entity_id = ? AND kind = 'skipped' AND actor = 'system' "
        "AND json_extract(detail, '$.reason') = ? LIMIT 1", (row["message_id"], _RULE_CHANGED)).fetchone()
    return by_rule is not None, row["message_id"]


def _target(conn: sqlite3.Connection, cfg: SendConfig, rows: dict[str, accounts.AccountRow], company_id: int,
            pins: dict[int, int]) -> tuple[accounts.AccountRow | None, str]:
    """The account that sends this company now, and why: its pin when that account sends, else its lane's account.
    (None, reason) when neither can be decided."""
    survivor = canonical_company(conn, company_id)
    pinned = next((r for r in rows.values() if r.account_id == pins.get(survivor)), None)
    if pinned is not None and pinned.cfg.sends:
        return pinned, "pinned"
    lane = accounts.lane_of(conn, survivor)
    if lane == "general" and not has_list():
        return None, "lane_unknown"  # no H-1B list to read: `lane_of` can only say general, so do not guess
    lane_cfg = cfg.lane_account(lane)
    if lane_cfg is None or lane_cfg.address not in rows:
        return None, "no_account"
    return rows[lane_cfg.address], lane


def reopen_resting(conn: sqlite3.Connection, cfg: SendConfig, *, today: date, now: str,
                   per_day: int = DEFAULT_PER_DAY, apply: bool = True) -> RehomeReport:
    """Reopen every touch the rule above covers. With `apply` false, nothing is written and the report says what
    would be. `today` is the New York date; `per_day` follow-ups fall due per target account per business day,
    oldest first email first, starting the next business day. Idempotent: a reopened touch is open, so the next run
    does not find it."""
    if per_day < 1:
        raise ValueError("per_day must be at least 1")
    stamp = iso_utc(now)
    report = RehomeReport(dry_run=not apply)
    rows = accounts.sync(conn, cfg, stamp) if apply else accounts.in_play(conn, cfg)
    by_id = {r.account_id: r for r in rows.values()}
    pins = {r["company_id"]: r["account_id"] for r in conn.execute("SELECT company_id, account_id FROM company_sender")}
    companies = company_map(conn)
    held = held_survivors(companies)
    no_go_people, no_go_companies = no_go_sets(conn, companies)
    replied = replied_people(conn)
    counts: dict[int, int] = {}
    with atomic(conn, "reopen_resting"):
        for t in _candidates(conn):
            touch_id = t["touch_id"]
            old = by_id.get(t["account_id"] if t["account_id"] is not None else 1)
            if old is None or old.cfg.sends:
                continue  # its account still sends: not this rule's
            ok, skipped_id = _skipped_by_rule(conn, touch_id)
            if not ok:
                report.skipped.append((touch_id, "stopped_by_him"))
                continue
            survivor = resolve_company(companies, t["company_id"])[-1]
            status = companies[survivor]["status"]
            if (t["person_id"] in no_go_people or survivor in no_go_companies or t["person_id"] in replied
                    or survivor in held or status in ("closed", "removed")
                    or companies[survivor]["paused_at"] is not None):
                report.skipped.append((touch_id, "stop_on_person_or_company"))
                continue
            if not (t["email"] or "").strip() or bounced_before(conn, t["email"]):
                report.skipped.append((touch_id, "no_address_or_bounced"))
                continue
            target, why = _target(conn, cfg, rows, t["company_id"], pins)
            if target is None:
                report.skipped.append((touch_id, why))
                continue
            slot = counts.get(target.account_id, 0)
            counts[target.account_id] = slot + 1
            due_on = cal.add_business_days(today, 1 + slot // per_day, cfg).isoformat()
            lane = why if why in ("sponsor", "general") else accounts.lane_of(conn, survivor)
            report.reopened.append(Reopened(touch_id, t["person_id"], survivor, old.account_id, target.account_id,
                                            lane, due_on))
            if not apply:
                continue
            if skipped_id is not None:
                conn.execute("DELETE FROM message WHERE message_id = ? AND state = 'skipped'", (skipped_id,))
            conn.execute("UPDATE touch SET state = 'open', close_reason = NULL, closed_at = NULL, account_id = ?, "
                         "rehomed_at = ?, updated_at = ?, revision = revision + 1 WHERE touch_id = ? "
                         "AND state = 'closed'", (target.account_id, stamp, stamp, touch_id))
            _plan_one(conn, touch_id, 1, due_on, survivor, stamp, new_thread=True)
            if pins.get(survivor) != target.account_id:
                accounts.pin(conn, survivor, target.account_id, by="rule", now=stamp)
                pins[survivor] = target.account_id
            append_event(conn, entity="touch", entity_id=touch_id, company_id=survivor, kind="reopened",
                         actor="rules", at=stamp, idempotency_key=f"reopened:{touch_id}",
                         detail={"reason": "resting_account", "ruling": "2026-11-26", "lane": lane,
                                 "from_account_id": old.account_id, "to_account_id": target.account_id,
                                 "previous_thread": t["gmail_thread_id"], "due_on": due_on})
    return report
