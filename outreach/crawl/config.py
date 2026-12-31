"""Loads outreach/crawl/config.toml into a validated CrawlConfig (#21)."""
from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass, field
import re
from datetime import date, datetime
from pathlib import Path

__all__ = ["ATS_HOSTS", "BigBoardConfig", "TiersConfig", "WorkdayGate", "CONFIG_PATH", "CrawlConfig", "load_crawl_config",
           "workday_dc"]

CONFIG_PATH = Path(__file__).with_name("config.toml")

# Each ATS the crawler has a reader for, and the host suffix every request of that reader goes to (its host bucket).
# A test keeps the names equal to `outreach.crawl.ats.supported_ats()`; it lives here so loading the config imports no
# adapter.
ATS_HOSTS = {
    "greenhouse": "greenhouse.io", "lever": "lever.co", "ashby": "ashbyhq.com", "smartrecruiters": "smartrecruiters.com",
    "workday": "myworkdayjobs.com", "workable": "workable.com", "oracle_orc": "oraclecloud.com",
    "rippling": "rippling.com", "breezy": "breezy.hr", "pinpoint": "pinpointhq.com", "teamtailor": "teamtailor.com",
    "recruitee": "recruitee.com", "bamboohr": "bamboohr.com", "jazzhr": "applytojob.com", "amazon": "amazon.jobs",
    "eightfold": "eightfold.ai",  # a tenant on its own host (careers.micron.com) is its own bucket
    # Single-company sites (#263): the exact host, so the rest of google.com and apple.com never shares their bucket.
    "google": "www.google.com", "apple": "jobs.apple.com",
    # iCIMS Jibe sites (#220): most sit on the company's own host (careers.jhuapl.edu), each its own bucket, spaced
    # by [ats_interval_s]; the ones iCIMS hosts share jibeapply.com, split per tenant.
    "icims": "jibeapply.com",
}

_INT_KEYS = ("floor_s", "ceiling_s", "age_divisor", "defer_s", "max_bytes", "max_redirects", "breaker_failures",
             "batch_rows", "decide_batch", "detail_per_read", "boards_per_tick", "tick_budget_s", "top_companies",
             "watch_interval_s", "watch_per_tick", "watch_min_text_chars", "stale_after_months", "body_refetch_days",
             "outage_grace_s", "check_budget_s", "check_skip_recent_s")
_NUM_KEYS = ("timeout_s", "default_host_interval_s")


@dataclass(frozen=True)
class TiersConfig:
    """How long a board on one of `ats` (one request a read) waits after a good read (#251): `hot_s` while a job at
    his level was first seen there in the last `hot_days`, `dead_s` once nothing new came for `dead_days`, `warm_s`
    otherwise. Boards on other ATSs keep the floor-and-ceiling rhythm."""
    hot_s: int = 900
    warm_s: int = 7200
    dead_s: int = 86400
    hot_days: int = 90
    dead_days: int = 90
    ats: tuple[str, ...] = ()
    # ATSs whose adapter has a head read (#251 part 2): a hot board waits hot_s and is checked with one newest-first
    # request until its normal interval since the last full read has passed.
    head_ats: tuple[str, ...] = ()


_WD_HOST = re.compile(r"(?:[a-z0-9-]+\.)?(wd[0-9]+)\.myworkdayjobs\.com")


def workday_dc(host: str) -> str | None:
    """The Workday data center (`wd5`) a host is on (`nvidia.wd5.myworkdayjobs.com`), else None."""
    m = _WD_HOST.fullmatch((host or "").lower().rstrip("."))
    return m.group(1) if m else None


@dataclass(frozen=True)
class WorkdayGate:
    """The Workday canary and sweep (`[workday_sweep]`, job plan step 3, 2026-12-22).

    A data center in `gated` (wd5, wd1, wd3, wd103, wd115: the ones that refused Knock from Nov 17) is read by the
    canary and the sweep only (`outreach.crawl.sweep`), never by the tick, the daily readers or anything else, whatever
    `[quiet_until]` says. `enabled` is the switch: False (off), True (on) or a moment (off until then, on from then).
    From `canary_from`, each gated data center sends one robots.txt, then at least `canary_gap_s` later one list page
    of its best board; both good on `canary_days` different days opens it. A refusal shuts it `shut_h` hours (24, then
    48, then 168, the last repeating). Still failing on each of `give_up_days` (days 15, 22 and 29 of the plan): given
    up for good. An open data center is read one request every `gap_s` seconds, at most `week_cap` a week: boards with
    a fitting job in the last `fit_days` days every `tier_a_days`, the rest every `tier_b_days`."""
    enabled: bool | datetime = False
    gated: tuple[str, ...] = ()
    canary_from: datetime | None = None
    give_up_days: tuple[date, ...] = ()
    canary_gap_s: int = 3600
    canary_days: int = 3
    shut_h: tuple[int, ...] = (24, 48, 168)
    gap_s: int = 1200
    week_cap: int = 400
    fit_days: int = 90
    tier_a_days: int = 7
    tier_b_days: int = 28
    known_in_a_row: int = 5
    bodies_per_read: int = 20

    def on(self, now: datetime) -> bool:
        """True when the canary and sweep may run at `now`: the switch is on (or its moment has come) and the canary's
        first day has come."""
        switch = self.enabled if isinstance(self.enabled, bool) else now >= self.enabled
        return switch and self.canary_from is not None and now >= self.canary_from


@dataclass(frozen=True)
class BigBoardConfig:
    """When a big board with few US engineering jobs waits a day (#152): at least `min_open` open postings, under
    `max_share` of them US engineering, none at his level first seen in the last `quiet_days`; then it is read at
    most every `interval_s` seconds."""
    min_open: int
    max_share: float
    quiet_days: int
    interval_s: int


@dataclass(frozen=True, eq=False)  # eq=False: host_interval_s is a dict, identity hashing is enough
class CrawlConfig:
    floor_s: int
    ceiling_s: int
    age_divisor: int
    defer_s: int
    user_agent: str
    timeout_s: float
    max_bytes: int
    max_redirects: int
    default_host_interval_s: float
    host_interval_s: dict[str, float]
    split_hosts: frozenset[str]  # buckets (host_interval_s keys) whose hosts are spaced one by one
    workers: dict[str, int]  # ATS name or "default" -> threads that list its boards at once (#158)
    breaker_failures: int
    batch_rows: int
    decide_batch: int
    detail_per_read: int
    boards_per_tick: int
    tick_budget_s: int
    top_companies: int
    watch_interval_s: int
    watch_per_tick: int
    watch_min_text_chars: int
    stale_after_months: int
    body_refetch_days: int
    outage_grace_s: int
    check_budget_s: int  # seconds a Check now run may take before it stops (#194); a progress row older than this plus 300 is stale
    check_skip_recent_s: int  # a Check now skips a board read in the last this many seconds (#194)
    check_ats: tuple[str, ...]  # the ATSs whose every active board a Check now reads (#194)
    ats_off: dict[str, str]  # ATS name -> why its reader is switched off (#46)
    big_board: BigBoardConfig
    tiers: TiersConfig = TiersConfig()
    # ATS name -> seconds between two requests to one host its reader sends to, on the host's own key (#220): for an
    # ATS whose tenants sit on their own domains, so no host suffix can bucket them (`polite.sent_by`).
    ats_interval_s: dict[str, float] = field(default_factory=dict)
    # A split bucket -> seconds between any two requests to it, whichever tenant (#327): a site that limits the
    # crawler's address across all its tenants (Workday since 2026-11-16) still gets spaced as one site.
    bucket_interval_s: dict[str, float] = field(default_factory=dict)
    # How long a site that tripped the breaker stays paused across runs (#327): its Retry-After when it sent one, else
    # pause_default_s, never more than pause_max_s.
    pause_default_s: int = 900
    # A host suffix -> the moment it may be asked again (`[quiet_until]`, 2026-12-22): until then nothing is sent to it or
    # to any subdomain, by the crawler or the daily readers; its boards are deferred as if its breaker were open, so
    # their state and postings stay as they are. A quiet period, set by hand, for a site whose block may be kept alive
    # by the refused requests themselves.
    quiet_until: dict[str, datetime] = field(default_factory=dict)
    pause_max_s: int = 21600
    # A switched-off ATS -> the earliest moment its owner says it comes back (`[ats_back]`, 2026-12-26). By
    # itself it turns nothing on.
    ats_back: dict[str, datetime] = field(default_factory=dict)
    # A switched-off ATS -> the hosts whose job lists turn it back on (`[ats_test]`, `outreach.crawl.comeback`): asked
    # once a day from its `ats_back` moment.
    ats_test: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # ATS -> seconds into a run after which its boards start no more (job board audit C): a slow multi-page reader's
    # share, so it never holds a run open. An ATS not named here has the whole run.
    ats_budget_s: dict[str, int] = field(default_factory=dict)
    # Starved boards (unread for more than twice their normal interval) that may go first in one run, per ATS (#335).
    starved_per_ats: int = 100
    # The Workday canary and sweep (`[workday_sweep]`, 2026-12-22): the data centers only they may read.
    workday_gate: WorkdayGate = WorkdayGate()

    def reads(self, ats: str) -> bool:
        """False for an ATS whose reader is switched off: its boards are never read, probed or slug-probed."""
        return ats not in self.ats_off

    def quiet_host(self, host: str, now: datetime) -> tuple[str, datetime] | None:
        """The `[quiet_until]` suffix `host` is (or is a subdomain of) with its end, while `now` is before that end."""
        host = (host or "").lower().rstrip(".")
        for suffix, until in self.quiet_until.items():
            if (host == suffix or host.endswith("." + suffix)) and now < until:
                return suffix, until
        return None

    def gated_dc(self, host: str) -> str | None:
        """The gated Workday data center (`[workday_sweep] gated`) the host is on, else None. Nothing but the canary and
        the sweep may send to it."""
        dc = workday_dc(host)
        return dc if dc is not None and dc in self.workday_gate.gated else None

    def off_host(self, host: str) -> str | None:
        """The switched-off ATS whose host suffix `host` is (or is a subdomain of), else None."""
        host = (host or "").lower().rstrip(".")
        for ats in self.ats_off:
            suffix = ATS_HOSTS[ats]
            if host == suffix or host.endswith("." + suffix):
                return ats
        return None


def _is_number(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_positive(v: object) -> bool:
    return _is_number(v) and math.isfinite(v) and v > 0


def _load_big_board(table: object, floor_s: int, ceiling_s: int) -> BigBoardConfig:
    if not isinstance(table, dict):
        raise ValueError("big_board must be a table")
    for key in ("min_open", "max_share", "quiet_days", "interval_s"):
        if key not in table:
            raise KeyError(f"big_board.{key} is missing from the config")

    def whole(key: str, low: int, high: int | None = None) -> int:
        v = table[key]
        if not isinstance(v, int) or isinstance(v, bool) or v < low or (high is not None and v > high):
            span = f"at least {low}" if high is None else f"{low} to {high}"
            raise ValueError(f"big_board.{key} must be a whole number {span}, got {v!r}")
        return v

    share = table["max_share"]
    if not _is_number(share) or not math.isfinite(share) or not 0 < share <= 1:
        raise ValueError(f"big_board.max_share must be a number above 0 and at most 1, got {share!r}")
    return BigBoardConfig(min_open=whole("min_open", 1), max_share=float(share), quiet_days=whole("quiet_days", 1, 365),
                          interval_s=whole("interval_s", floor_s, ceiling_s))


def _load_tiers(table: object, name: str) -> TiersConfig:
    if not isinstance(table, dict):
        raise ValueError("tiers must be a table")
    keys = ("hot_s", "warm_s", "dead_s", "hot_days", "dead_days", "ats", "head_ats")
    unknown = sorted(set(table) - set(keys))
    if unknown:
        raise ValueError(f"[tiers] has unknown key(s): {', '.join(unknown)}")
    for key in keys:
        if key not in table:
            raise KeyError(f"tiers.{key} is missing from {name}")
    for key in keys[:-2]:
        v = table[key]
        if not isinstance(v, int) or isinstance(v, bool) or v < 60:
            raise ValueError(f"tiers.{key} must be a whole number of at least 60, got {v!r}")
    if not table["hot_s"] <= table["warm_s"] <= table["dead_s"]:
        raise ValueError("tiers must wait hot_s <= warm_s <= dead_s")
    for key in ("ats", "head_ats"):
        if not isinstance(table[key], list) or not all(a in ATS_HOSTS for a in table[key]):
            raise ValueError(f"tiers.{key} must list ATSs the crawler reads, got {table[key]!r}")
    if set(table["ats"]) & set(table["head_ats"]):
        raise ValueError("an ATS is in tiers.ats or tiers.head_ats, not both")
    return TiersConfig(hot_s=table["hot_s"], warm_s=table["warm_s"], dead_s=table["dead_s"],
                       hot_days=table["hot_days"], dead_days=table["dead_days"], ats=tuple(dict.fromkeys(table["ats"])),
                       head_ats=tuple(dict.fromkeys(table["head_ats"])))


def _load_quiet(table: object) -> dict[str, datetime]:
    """`[quiet_until]`: host suffixes, each with a date and time that carries its UTC offset (2027-01-05T00:00:00Z)."""
    if not isinstance(table, dict):
        raise ValueError("quiet_until must be a table of host suffixes, each with the date and time it may be asked again")
    out = {}
    for host, until in table.items():
        if not isinstance(host, str) or not host.strip() or "/" in host:
            raise ValueError(f"quiet_until names {host!r}, which is not a host suffix")
        if not isinstance(until, datetime) or until.tzinfo is None:
            raise ValueError(f"quiet_until.{host} must be a date and time with its offset, such as "
                             f"2027-01-05T00:00:00Z, got {until!r}")
        out[host.strip().lower().rstrip(".")] = until
    return out


def _load_back(table: object) -> dict[str, datetime]:
    """`[ats_back]`: ATS names, each with a date and time that carries its UTC offset. A line left behind once its
    reader is on again is harmless: turning a reader on stays one deleted line in `[ats_off]`."""
    if not isinstance(table, dict):
        raise ValueError("ats_back must be a table of ATS names, each with the date and time it may be back")
    for ats, at in table.items():
        if ats not in ATS_HOSTS:
            raise ValueError(f"ats_back names {ats}, which is not an ATS the crawler reads")
        if not isinstance(at, datetime) or at.tzinfo is None:
            raise ValueError(f"ats_back.{ats} must be a date and time with its offset, such as 2026-12-29T05:00:00Z, "
                             f"got {at!r}")
    return dict(table)


def _load_test(table: object, back: dict[str, datetime]) -> dict[str, tuple[str, ...]]:
    """`[ats_test]`: ATS names, each with the hosts to ask; each needs its `[ats_back]` time, when the asking starts."""
    if not isinstance(table, dict):
        raise ValueError("ats_test must be a table of ATS names, each with a list of hosts")
    for ats, hosts in table.items():
        if ats not in back:
            raise ValueError(f"ats_test.{ats} has no time under [ats_back] to start from")
        if not isinstance(hosts, list) or not hosts or not all(isinstance(h, str) and h.strip() for h in hosts):
            raise ValueError(f"ats_test.{ats} must be a list of hosts, got {hosts!r}")
    return {ats: tuple(hosts) for ats, hosts in table.items()}


_GATE_WHOLE = {"canary_gap_s": (3600, 86400), "canary_days": (1, 14), "gap_s": (60, 86400), "week_cap": (1, 5000),
               "fit_days": (1, 365), "tier_a_days": (1, 90), "tier_b_days": (1, 365), "known_in_a_row": (1, 20),
               "bodies_per_read": (0, 100)}


def _load_gate(table: object) -> WorkdayGate:
    """`[workday_sweep]`: the switch, the gated data centers in canary order, the gate dates and the sweep's numbers."""
    if not isinstance(table, dict):
        raise ValueError("workday_sweep must be a table")
    keys = ("enabled", "gated", "canary_from", "give_up_days", "shut_h", *_GATE_WHOLE)
    unknown = sorted(set(table) - set(keys))
    if unknown:
        raise ValueError(f"[workday_sweep] has unknown key(s): {', '.join(unknown)}")
    for key in keys:
        if key not in table:
            raise KeyError(f"workday_sweep.{key} is missing from the config")
    enabled = table["enabled"]
    if not isinstance(enabled, bool) and not (isinstance(enabled, datetime) and enabled.tzinfo is not None):
        raise ValueError("workday_sweep.enabled must be false, true, or a date and time with its offset (off until "
                         f"then), got {enabled!r}")
    gated = table["gated"]
    if (not isinstance(gated, list) or not all(isinstance(g, str) and re.fullmatch(r"wd[0-9]+", g) for g in gated)
            or len(set(gated)) != len(gated)):
        raise ValueError(f"workday_sweep.gated must list Workday data centers once each, such as wd5, got {gated!r}")
    start = table["canary_from"]
    if not isinstance(start, datetime) or start.tzinfo is None:
        raise ValueError(f"workday_sweep.canary_from must be a date and time with its offset, got {start!r}")
    days = table["give_up_days"]
    if (not isinstance(days, list) or not all(isinstance(d, date) and not isinstance(d, datetime) for d in days)
            or days != sorted(set(days)) or (days and days[0] < start.date())):
        raise ValueError("workday_sweep.give_up_days must list dates in order, none before canary_from's day, "
                         f"got {days!r}")
    shut = table["shut_h"]
    if (not isinstance(shut, list) or not shut
            or not all(isinstance(h, int) and not isinstance(h, bool) and 1 <= h <= 24 * 60 for h in shut)
            or shut != sorted(shut)):
        raise ValueError(f"workday_sweep.shut_h must list hours from 1, growing, got {shut!r}")
    whole = {}
    for key, (low, high) in _GATE_WHOLE.items():
        v = table[key]
        if not isinstance(v, int) or isinstance(v, bool) or not low <= v <= high:
            raise ValueError(f"workday_sweep.{key} must be a whole number from {low} to {high}, got {v!r}")
        whole[key] = v
    if whole["tier_a_days"] > whole["tier_b_days"]:
        raise ValueError("workday_sweep.tier_a_days must not be more than tier_b_days")
    return WorkdayGate(enabled=enabled, gated=tuple(gated), canary_from=start, give_up_days=tuple(days),
                       shut_h=tuple(shut), **whole)


def load_crawl_config(path: Path = CONFIG_PATH) -> CrawlConfig:
    path = Path(path)
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    for key in (*_INT_KEYS, *_NUM_KEYS, "user_agent", "host_interval_s", "split_hosts", "workers",
                "ats_off", "big_board", "check_ats", "tiers", "ats_interval_s"):
        if key not in data:
            raise KeyError(f"{key} is missing from {path.name}")
    for key in _INT_KEYS:
        if not isinstance(data[key], int) or isinstance(data[key], bool):
            raise ValueError(f"{key} must be a whole number, got {data[key]!r}")
    for key in _NUM_KEYS:
        if not _is_number(data[key]):
            raise ValueError(f"{key} must be a number, got {data[key]!r}")
    if not isinstance(data["user_agent"], str) or not data["user_agent"].strip():
        raise ValueError("user_agent must be a non-empty string")
    hosts = data["host_interval_s"]
    if not isinstance(hosts, dict) or not all(_is_positive(v) for v in hosts.values()):
        raise ValueError("host_interval_s must map host suffixes to finite seconds above 0")
    split = data["split_hosts"]
    if not isinstance(split, list) or not all(isinstance(h, str) and h.strip() for h in split):
        raise ValueError("split_hosts must be a list of host suffixes, each one a host_interval_s key")
    unknown = sorted(h for h in split if h.lower() not in {k.lower() for k in hosts})
    if unknown:
        raise ValueError(f"split_hosts names {', '.join(unknown)}, which is not a host_interval_s key")
    workers = data["workers"]
    if not isinstance(workers, dict):
        raise ValueError("workers must be a table of thread counts per ATS, with a default")
    if "default" not in workers:
        raise ValueError("workers.default is missing from the config")
    for name, n in workers.items():
        if name != "default" and name not in ATS_HOSTS:
            raise ValueError(f"workers.{name} is not an ATS the crawler reads (it reads: {', '.join(sorted(ATS_HOSTS))})")
        if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= 16:
            raise ValueError(f"workers.{name} must be a whole number 1 to 16, got {n!r}")
    off = data["ats_off"]
    if not isinstance(off, dict):
        raise ValueError("ats_off must be a table of ATS names, each with the reason its reader is off")
    for ats, reason in off.items():
        if ats not in ATS_HOSTS:
            raise ValueError(f"ats_off names {ats}, which is not an ATS the crawler reads "
                             f"(it reads: {', '.join(sorted(ATS_HOSTS))})")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"ats_off.{ats} must give the reason its reader is off, as text")

    if "@" in data["user_agent"]:
        raise ValueError("user_agent must not carry an email address")
    for key in _INT_KEYS:
        if key not in ("max_redirects", "batch_rows", "stale_after_months", "check_budget_s",
                       "check_skip_recent_s") and data[key] <= 0:
            raise ValueError(f"{key} must be positive, got {data[key]}")
    if data["max_redirects"] < 0:
        raise ValueError(f"max_redirects must not be negative, got {data['max_redirects']}")
    if data["floor_s"] > data["ceiling_s"]:
        raise ValueError(f"floor_s ({data['floor_s']}) must be at most ceiling_s ({data['ceiling_s']})")
    if not 2000 <= data["batch_rows"] <= 5000:
        raise ValueError(f"batch_rows must be 2000 to 5000, got {data['batch_rows']}")
    if not 1 <= data["stale_after_months"] <= 60:
        raise ValueError(f"stale_after_months must be 1 to 60, got {data['stale_after_months']}")
    if not 60 <= data["check_budget_s"] <= 3600:
        raise ValueError(f"check_budget_s must be 60 to 3600, got {data['check_budget_s']}")
    if data["check_skip_recent_s"] < 0:
        raise ValueError(f"check_skip_recent_s must not be negative, got {data['check_skip_recent_s']}")
    check_ats = data["check_ats"]
    if not isinstance(check_ats, list) or not all(isinstance(a, str) for a in check_ats):
        raise ValueError("check_ats must be a list of ATS names")
    unknown_ats = sorted(a for a in check_ats if a not in ATS_HOSTS)
    if unknown_ats:
        raise ValueError(f"check_ats names {', '.join(unknown_ats)}, which is not an ATS the crawler reads "
                         f"(it reads: {', '.join(sorted(ATS_HOSTS))})")
    for key in _NUM_KEYS:
        if not _is_positive(data[key]):
            raise ValueError(f"{key} must be a finite number above 0, got {data[key]!r}")

    big = _load_big_board(data["big_board"], data["floor_s"], data["ceiling_s"])
    per_ats = data["ats_interval_s"]
    if not isinstance(per_ats, dict):
        raise ValueError("ats_interval_s must be a table of seconds per ATS")
    for ats, seconds in per_ats.items():
        if ats not in ATS_HOSTS:
            raise ValueError(f"ats_interval_s names {ats}, which is not an ATS the crawler reads "
                             f"(it reads: {', '.join(sorted(ATS_HOSTS))})")
        if not _is_positive(seconds):
            raise ValueError(f"ats_interval_s.{ats} must be finite seconds above 0, got {seconds!r}")

    per_bucket = data.get("bucket_interval_s", {})
    if not isinstance(per_bucket, dict):
        raise ValueError("bucket_interval_s must be a table of seconds per split bucket")
    for bucket, seconds in per_bucket.items():
        if bucket.lower() not in {h.lower() for h in split}:
            raise ValueError(f"bucket_interval_s names {bucket}, which is not a split_hosts entry")
        if not _is_positive(seconds):
            raise ValueError(f"bucket_interval_s.{bucket} must be finite seconds above 0, got {seconds!r}")
    pauses = {}
    for key in ("pause_default_s", "pause_max_s"):
        if key in data:
            if not isinstance(data[key], int) or isinstance(data[key], bool) or data[key] < 60:
                raise ValueError(f"{key} must be whole seconds, at least 60, got {data[key]!r}")
            pauses[key] = data[key]
    if pauses.get("pause_default_s", 900) > pauses.get("pause_max_s", 21600):
        raise ValueError("pause_default_s must not be more than pause_max_s")

    shares = data.get("ats_budget_s", {})
    if not isinstance(shares, dict):
        raise ValueError("ats_budget_s must be a table of seconds per ATS")
    for ats, seconds in shares.items():
        if ats not in ATS_HOSTS:
            raise ValueError(f"ats_budget_s names {ats}, which is not an ATS the crawler reads "
                             f"(it reads: {', '.join(sorted(ATS_HOSTS))})")
        if not isinstance(seconds, int) or isinstance(seconds, bool) or not 30 <= seconds <= data["tick_budget_s"]:
            raise ValueError(f"ats_budget_s.{ats} must be whole seconds from 30 to tick_budget_s, got {seconds!r}")

    kwargs = {k: data[k] for k in (*_INT_KEYS, *_NUM_KEYS, "user_agent")}
    kwargs["ats_budget_s"] = dict(shares)
    if "starved_per_ats" in data:
        n = data["starved_per_ats"]
        if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= data["boards_per_tick"]:
            raise ValueError(f"starved_per_ats must be a whole number from 1 to boards_per_tick, got {n!r}")
        kwargs["starved_per_ats"] = n
    kwargs["bucket_interval_s"] = {k.lower(): float(v) for k, v in per_bucket.items()}
    kwargs.update(pauses)
    kwargs["host_interval_s"] = {k.lower(): float(v) for k, v in hosts.items()}
    kwargs["split_hosts"] = frozenset(h.lower() for h in split)
    kwargs["workers"] = dict(workers)
    kwargs["ats_off"] = {ats: reason.strip() for ats, reason in off.items()}
    kwargs["big_board"] = big
    kwargs["ats_interval_s"] = {ats: float(v) for ats, v in per_ats.items()}
    kwargs["tiers"] = _load_tiers(data["tiers"], path.name)
    kwargs["check_ats"] = tuple(dict.fromkeys(check_ats))
    kwargs["quiet_until"] = _load_quiet(data.get("quiet_until", {}))
    kwargs["ats_back"] = _load_back(data.get("ats_back", {}))
    kwargs["ats_test"] = _load_test(data.get("ats_test", {}), kwargs["ats_back"])
    if "workday_sweep" not in data:  # required: deleting it would let the tick read the gated data centers again
        raise KeyError(f"workday_sweep is missing from {path.name}")
    kwargs["workday_gate"] = _load_gate(data["workday_sweep"])
    return CrawlConfig(**kwargs)
