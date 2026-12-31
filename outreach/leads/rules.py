"""Which founder posts are his (#341, #9 founder posts ruling 2026-11-30).

A DMtheFounder role is `fit` when it is an engineering role that the Jobs list's `[role]` allowlist passes, or whose
own role category is one of `fit_categories`, and nothing says it is outside the US. The Jobs list's location rules
decide first; `extra_non_us` and `non_us_currency` add what they do not know. An unknown place is kept. A post he
pasted is always shown, so it gets only a warning.
"""
from __future__ import annotations

import functools
import re
import tomllib
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

from outreach.rules.config import default_config
from outreach.rules.location import us_status
from outreach.rules.role import role_of

__all__ = ["CONFIG_PATH", "LeadsConfig", "clip_warning", "dmtf_verdict", "load_leads_config"]

CONFIG_PATH = Path(__file__).with_name("config.toml")
SEARCH_URL = "https://x.com/search?q={}&f=live"


@dataclass(frozen=True)
class LeadsConfig:
    enabled: bool
    sample_url: str
    oembed_url: str
    fit_categories: tuple[str, ...]
    out_titles: tuple[str, ...]
    extra_non_us: tuple[str, ...]
    non_us_currency: tuple[str, ...]
    searches: tuple[tuple[str, str], ...]  # (label, x.com search URL)


@functools.cache
def load_leads_config(path: Path = CONFIG_PATH) -> LeadsConfig:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    searches = tuple((s["label"], SEARCH_URL.format(urllib.parse.quote(s["query"], safe="")))
                     for s in raw.get("searches", []))
    return LeadsConfig(enabled=bool(raw["enabled"]), sample_url=raw["sample_url"], oembed_url=raw["oembed_url"],
                       fit_categories=tuple(raw["fit_categories"]),
                       out_titles=tuple(raw["out_titles"]), extra_non_us=tuple(raw["extra_non_us"]),
                       non_us_currency=tuple(raw["non_us_currency"]), searches=searches)


@functools.cache
def _words(words: tuple[str, ...]) -> re.Pattern:
    return re.compile(r"(?<!\w)(?:" + "|".join(re.escape(w) for w in words) + r")(?!\w)", re.IGNORECASE)


def _outside_us(location: str | None, title: str) -> bool:
    cfg = load_leads_config()
    if us_status(location or "", None, default_config(), title) == "no":
        return True
    return bool(location) and bool(_words(cfg.extra_non_us).search(location))


def dmtf_verdict(title: str, functions: tuple[str, ...], role_category: str | None, location: str | None, *,
                 salary: str | None = None) -> tuple[str, str]:
    """(`fit` or `other`, why in plain words) for one DMtheFounder role."""
    cfg = load_leads_config()
    if "engineering" not in functions:
        return "other", "Not an engineering role."
    if _outside_us(location, title):
        return "other", f"Outside the US: {location}."
    if salary and any(mark in salary for mark in cfg.non_us_currency):
        return "other", f"Pay is not in dollars: {salary}."
    if (word := _words(cfg.out_titles).search(title)) is not None:
        return "other", f"Not one of your roles ({word.group(0).lower()})."
    if role_of(title, default_config()) == "software":
        return "fit", "Software role."
    if role_category in cfg.fit_categories:
        return "fit", f"{role_category.capitalize()} role."
    return "other", f"Not one of your roles ({role_category or 'no category'})."


def clip_warning(text: str) -> str:
    """'' when the post names one of his roles; else a plain warning. A pasted post is shown either way."""
    return "" if role_of(text, default_config()) == "software" else "No software role named in the post."
