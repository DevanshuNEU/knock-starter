"""The hide policy: which companies the owner never sees (#6, #9). Ranking writes no `no_go` row.

Hidden only with evidence. `outreach.rules.passes()` is the posting-level half and is called, never restated; this
module adds the company level, in this order:

1. an active `no_go` row set after the latest lift of the company's group (merged duplicates included); else a
   lifted one cancels every hide below, whatever its reason (he put the company back on the list on purpose: it
   stays shown and ranked, and only a new active row he set, or one from the company's reply, hides it again; a
   `rules`, `claude` or `import` row never does);
2. `tiny`: a size on record of `hide.tiny_at_most` (10) people or fewer, on evidence of a trusted confidence (`size`,
   else `headcount`; the high end of a range when it has one). His ranking rule (2026-12-21): small companies stay
   only with more than 10 people.

No size hides any more (his ranking rule, 2026-12-21: big companies first, they hire through a steady process). A
size over 300, the giants list and the likely-large signs feed the `big` signal, which ranks a company first; none
of them hides it. `over_size` stays a hide kind so a score row stored before still reads.

A sponsorship refusal is not a hide (#154, #9 2026-11-01): the company stays
shown and ranked, the posting carries the flag, and no `no_go` row is written. The refusals are still collected, for
the sponsorship-conflict review item and flag (a refusal and a sponsoring posting at one company). Older `no_go` rows
the ranker wrote stay: a no-go is his to lift.

A stale posting neither refuses nor sponsors (ruling 2026-10-22), and a posting on a doubtful board counts for
nothing (ruling 7). Unknown size is neutral: most startups have no size on file. A `tiny` hide keeps the company off
the ranked list (so off the plan, the fresh lane and the bench) and on the No-go page's hidden list, and writes
nothing.
"""
from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass

from outreach.crawl.stale import Stale
from outreach.ranking.common import clean_text, size_order_key
from outreach.ranking.config import RankerConfig
from outreach.rules import Decision, passes

__all__ = ["HIDE_KINDS", "posting_visible", "Refusal", "SizeEvidence", "HideInputs", "Hide", "load_hide_inputs",
           "decide_hide"]

# `no_sponsorship` (#154) and `over_size` (2026-12-21) are no longer decided; they stay kinds so a score row stored
# before still reads.
HIDE_KINDS = ("no_go", "tiny", "over_size", "no_sponsorship")
_SPONSORS = ("yes", "opt_only")
_QUOTE_MAX = 300
# The no_go sources that undo his lift when set after it: his own row and the company's own reply. Claude is not him,
# an import replays old lists, and rules are automation.
_OVERRIDE_LIFT = ("owner", "reply")
# Decisions are joined by key under the current ruleset, not through the current_decision view, which is a scan.
_DECISION_QUERY = (
    "SELECT p.posting_id, p.company_id, p.board_id, d.lane, d.us, d.sponsorship, d.sponsorship_quote, "
    "d.provisional FROM posting p JOIN decision d ON d.posting_id = p.posting_id "
    "AND d.ruleset_version = (SELECT ruleset_version FROM ruleset WHERE is_current = 1) "
    "WHERE p.closed_at IS NULL AND d.sponsorship IN ('no', 'yes', 'opt_only') ORDER BY p.posting_id")


def posting_visible(d: Decision) -> bool:
    """Whether a posting can be shown: `passes()` for engineering; an intern posting goes through `passes()` as if
    it were engineering, because `passes()` drops interns and lane 2 shows them (design section 8)."""
    if d.lane == "engineering":
        return passes(d)
    if d.lane == "intern":
        return passes(dataclasses.replace(d, lane="engineering"))
    return False


@dataclass(frozen=True)
class Refusal:
    posting_id: int
    provisional: bool
    quote: str


@dataclass(frozen=True)
class SizeEvidence:
    low: int
    high: int | None
    confidence: str
    source_ref: str
    evidence_id: int
    locked: bool = False  # set by hand: a guess he locked is his own call, not a guess to review


@dataclass(frozen=True)
class HideInputs:
    company_id: int
    no_go: str | None  # 'active', 'lifted' or None
    no_go_reason: str
    refusals: tuple[Refusal, ...]
    sponsors: tuple[int, ...]  # open, live, trusted postings whose decision says yes or opt_only
    size: SizeEvidence | None

    @property
    def conflict(self) -> bool:
        """A refusal and a sponsoring posting at once: the company is flagged for review (ruling 9)."""
        return bool(self.refusals) and bool(self.sponsors)


@dataclass(frozen=True)
class Hide:
    kind: str
    reason: str
    provisional: bool
    posting_id: int | None = None
    quote: str = ""

    def __post_init__(self) -> None:
        if self.kind not in HIDE_KINDS:
            raise ValueError(f"hide kind must be one of {HIDE_KINDS}, got {self.kind!r}")

    def to_json(self) -> dict:
        return {"kind": self.kind, "reason": self.reason, "provisional": self.provisional}


def _one_line(text: str) -> str:
    line = clean_text(" ".join(text.split()))
    return line if len(line) <= _QUOTE_MAX else line[:_QUOTE_MAX - 3].rstrip() + "..."


def load_hide_inputs(conn: sqlite3.Connection, canon: dict[int, int], doubtful: frozenset[int],
                     stale: Mapping[int, Stale]) -> dict[int, HideInputs]:
    """The hide inputs of every surviving company, one query per table. Everything counts for `canon[company_id]`."""
    def owner(cid: int) -> int:
        return canon.get(cid, cid)

    refusals: dict[int, list[Refusal]] = {}
    sponsors: dict[int, list[int]] = {}
    for r in conn.execute(_DECISION_QUERY):
        if r["board_id"] in doubtful or r["posting_id"] in stale:
            continue  # an untrusted or stale posting is neither a refusal nor a sponsor
        cid = owner(r["company_id"])
        if r["sponsorship"] in _SPONSORS:
            sponsors.setdefault(cid, []).append(r["posting_id"])
        elif r["lane"] == "engineering" and r["us"] != "no":
            refusals.setdefault(cid, []).append(
                Refusal(r["posting_id"], bool(r["provisional"]), r["sponsorship_quote"]))

    # Per surviving company (its merged duplicates included): an active row counts only when it was set after the
    # group's latest lift, so a lift on one company is not undone by an older active row on a duplicate. After a
    # lift, only a row he set or one from the company's own reply hides again (_OVERRIDE_LIFT): a 'rules', 'claude'
    # or 'import' row (say, on a duplicate merged in later) never overrides his choice.
    lifted_at: dict[int, str] = {}
    actives: dict[int, list[tuple[str, int, str, str]]] = {}
    for r in conn.execute("SELECT no_go_id, company_id, reason, source, created_at, lifted_at FROM no_go "
                          "WHERE company_id IS NOT NULL"):
        cid = owner(r["company_id"])
        if r["lifted_at"] is not None:
            lifted_at[cid] = max(lifted_at.get(cid, ""), r["lifted_at"])
        else:
            actives.setdefault(cid, []).append((r["created_at"], r["no_go_id"], r["reason"], r["source"]))
    no_go: dict[int, tuple[str, str]] = {}
    for cid in set(lifted_at) | set(actives):
        if cid in lifted_at:
            later = [a for a in actives.get(cid, ()) if a[0] > lifted_at[cid] and a[3] in _OVERRIDE_LIFT]
        else:
            later = list(actives.get(cid, ()))
        no_go[cid] = ("active", max(later)[2]) if later else ("lifted", "")

    size: dict[int, tuple[tuple, SizeEvidence]] = {}
    for r in conn.execute("SELECT evidence_id, company_id, fact, num_low, num_high, confidence, locked, source_ref, "
                          "recorded_at FROM company_fact WHERE fact IN ('size', 'headcount')"):
        cid = owner(r["company_id"])
        key = size_order_key(r)  # across the companies merged into one, as the facts loader picks
        if cid not in size or key > size[cid][0]:
            size[cid] = (key, SizeEvidence(r["num_low"], r["num_high"], r["confidence"], r["source_ref"],
                                           r["evidence_id"], bool(r["locked"])))

    ids = set(canon.values()) | set(refusals) | set(sponsors) | set(no_go) | set(size)
    out: dict[int, HideInputs] = {}
    for cid in sorted(ids):
        state, reason = no_go.get(cid, (None, ""))
        out[cid] = HideInputs(cid, state, reason, tuple(refusals.get(cid, ())), tuple(sponsors.get(cid, ())),
                              size[cid][1] if cid in size else None)
    return out


def _span(s: SizeEvidence) -> str:
    return f"{s.low} to {s.high}" if s.high is not None else f"{s.low}"


def decide_hide(inputs: HideInputs, cfg: RankerConfig) -> Hide | None:
    """The company's hide, or None to show it. Pure. No size over any line hides (2026-12-21) and a sponsorship
    refusal never hides (#154)."""
    if inputs.no_go == "active":
        return Hide("no_go", f"On the no-go list: {inputs.no_go_reason.replace('_', ' ')}", False)
    if inputs.no_go == "lifted":
        return None  # lifted by hand: never hidden by a computed rule (controller ruling)
    s = inputs.size
    most = cfg.hide["tiny_at_most"]
    if s is not None and s.confidence in cfg.hide["size_confidences"]:
        people = s.high if s.high is not None else s.low
        if people <= most:
            source = f", {s.source_ref}" if s.source_ref else ""
            return Hide("tiny", _one_line(f"{most} or fewer people: {_span(s)} ({s.confidence} evidence{source})"),
                        False)
    return None
