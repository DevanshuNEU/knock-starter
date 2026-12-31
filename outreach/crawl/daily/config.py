"""Loads outreach/crawl/daily/config.toml into a validated DailyConfig (#7B)."""
from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["READERS", "READER_OF", "CONFIG_PATH", "DailyConfig", "load_daily_config", "daily_kinds"]

CONFIG_PATH = Path(__file__).with_name("config.toml")
READERS = ("workday_sitemap", "careers_site", "jobvite")
# Which reader reads a board of each kind (board.ats). Kept here, beside the switches, so a caller can ask whether a
# kind is read without importing the readers (and their Workday address rules).
READER_OF = {"workday": "workday_sitemap", "careers_site": "careers_site", "jobvite": "jobvite"}


@dataclass(frozen=True)
class DailyConfig:
    page_gap_s: float = 3.0
    workday_gap_s: float = 10.0
    reads_per_tick: int = 40
    budget_s: int = 300
    pages_per_read: int = 40
    sitemap_files_max: int = 25
    jobvite_pages_max: int = 20
    read_every_h: int = 24
    retry_days: tuple[int, ...] = (1, 1, 2, 3)
    workday_after_h: int = 20
    robots_keep_h: int = 24
    off: dict[str, str] = field(default_factory=dict)  # reader -> why it is switched off

    def reads(self, reader: str) -> bool:
        return reader not in self.off

    def retry_after_days(self, fails: int) -> int:
        """Days to wait after the `fails`-th failure in a row (1 is the first)."""
        return self.retry_days[min(max(fails, 1), len(self.retry_days)) - 1]


_WHOLE = {"reads_per_tick": (1, 500), "budget_s": (10, 3600), "pages_per_read": (0, 500),
          "sitemap_files_max": (1, 200), "jobvite_pages_max": (1, 100), "read_every_h": (20, 168),
          "workday_after_h": (1, 168), "robots_keep_h": (1, 24)}
_SECONDS = {"page_gap_s": (1.0, 60.0), "workday_gap_s": (1.0, 120.0)}


def load_daily_config(path: Path = CONFIG_PATH) -> DailyConfig:
    path = Path(path)
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    known = set(_WHOLE) | set(_SECONDS) | {"retry_days", "off"}
    unknown = sorted(set(data) - known)
    if unknown:
        raise ValueError(f"{path.name} has unknown key(s): {', '.join(unknown)}")
    kwargs: dict = {}
    for key, (low, high) in _WHOLE.items():
        if key in data:
            v = data[key]
            if not isinstance(v, int) or isinstance(v, bool) or not low <= v <= high:
                raise ValueError(f"{key} must be a whole number from {low} to {high}, got {v!r}")
            kwargs[key] = v
    for key, (low, high) in _SECONDS.items():
        if key in data:
            v = data[key]
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or not low <= v <= high:
                raise ValueError(f"{key} must be seconds from {low} to {high}, got {v!r}")
            kwargs[key] = float(v)
    if "retry_days" in data:
        days = data["retry_days"]
        if (not isinstance(days, list) or not days
                or not all(isinstance(d, int) and not isinstance(d, bool) and 1 <= d <= 7 for d in days)):
            raise ValueError(f"retry_days must list whole days from 1 to 7, got {days!r}")
        kwargs["retry_days"] = tuple(days)
    off = data.get("off", {})
    if not isinstance(off, dict):
        raise ValueError("[off] must be a table of reader names, each with the reason it is off")
    for reader, why in off.items():
        if reader not in READERS:
            raise ValueError(f"[off] names {reader}, which is not one of the readers ({', '.join(READERS)})")
        if not isinstance(why, str) or not why.strip():
            raise ValueError(f"off.{reader} must give the reason it is off, as text")
    kwargs["off"] = {r: w.strip() for r, w in off.items()}
    return DailyConfig(**kwargs)


def daily_kinds(daily: DailyConfig | None = None) -> frozenset[str]:
    """The board kinds only a once-a-day reader reads (careers_site, jobvite), less the ones switched off. The Workday
    sitemap reader is only a fallback for boards the Workday adapter reads, so `workday` is never one of them."""
    daily = load_daily_config() if daily is None else daily
    return frozenset(ats for ats, reader in READER_OF.items() if ats != "workday" and daily.reads(reader))
