"""Loads outreach/ranking/config.toml into a RankerConfig (#6).

`config.py` is part of the ranker version (see version.py). A missing section or key raises KeyError naming it, so a
typo in the TOML fails loudly instead of quietly turning a signal off.
"""
from __future__ import annotations

import functools
import math
import tomllib
from dataclasses import dataclass
from pathlib import Path

__all__ = ["CONFIG_PATH", "REQUIRED", "BOTTOM_WEIGHTS", "ORDER_WEIGHTS", "ZERO_WEIGHT_OK", "TILT_WEIGHT", "TILT_WEIGHTS",
           "RankerConfig", "load_ranker_config", "default_ranker_config"]

CONFIG_PATH = Path(__file__).with_name("config.toml")

# Every section and key a loaded config must have. Sections with no keys of their own are listed with ().
REQUIRED: dict[str, tuple[str, ...]] = {
    "ranker": ("keep_versions", "size_check_top_n", "many_postings", "lca_software_many", "funding_window_months",
               "lca_recent_years", "hn_post_days", "diff_min_rank_move", "diff_top_n", "lca_wage_min_filings"),
    "weights": ("live_role", "posting_sponsors", "everify", "cap_exempt", "pay_level", "lca_junior", "small",
                "reachable_person", "funding", "hiring_velocity", "staffing_risk", "large_later_stage", "interview_like",
                "profile_fit", "big", "sponsor_history"),
    "hide": ("size_over", "size_confidences", "likely_large_open_roles", "likely_large_lca_software", "tiny_at_most"),
    "live_role": ("intern_junior", "level_role", "any_us_role", "fresh_days", "fresh_bonus",
                  "tier_values", "early_career_max_age_days"),
    "posting_sponsors": ("yes", "opt_only"),
    "everify": ("enrolled", "not_enrolled"),
    "cap_exempt": ("confirmed", "likely"),
    "pay_level": ("basis", "level_1", "level_2", "level_3", "level_4"),
    "lca_junior": ("cap",),
    "funding": (),
    "small": ("max_headcount", "borderline_headcount", "early_stages", "later_stages", "early_value", "other_value",
              "borderline_value", "weak_flag_value", "band_tops", "band_values"),
    "large_later_stage": (),
    "reachable_person": ("role_kinds", "person", "hn_post"),
    "hiring_velocity": ("window_days", "min_roles", "values"),
    "staffing_risk": ("high", "medium", "promoted_high"),
    "interview_like": ("min_interview_companies", "min_matches", "confident_at", "max_weight_share"),
    "profile_fit": ("max_weight_share", "max_age_days", "floor"),
    "confidence": ("factor_high", "factor_medium", "factor_low", "evidence_old_days", "lca_pay_medium_filings",
                   "rank_high_share", "rank_low_share", "reason_count"),
}

# The weight that pushes a company to the bottom (see _check_bottom_weights). large_later_stage was the second one
# until 2026-12-21 (his ranking rule: big companies first); it is retired at weight 0.
BOTTOM_WEIGHTS = ("staffing_risk",)
# The order signals of his ranking rule (2026-12-21), most important first: a big company above every one that is not,
# then E-Verify or H-1B history. Each outweighs every weight after it (see _check_order_weights) and counts in full
# whatever its confidence (score.py).
ORDER_WEIGHTS = ("big", "sponsor_history")
# Weights that may be exactly 0.0 (switched off). Every other weight must be above 0. small and large_later_stage are
# retired at 0 (2026-12-21): size now ranks through `big`; their reasons stay stored.
ZERO_WEIGHT_OK = ("interview_like", "profile_fit", "small", "large_later_stage")
# The one-way interview tilt (#81), capped by _check_tilt.
TILT_WEIGHT = "interview_like"
# Every one-way lift, each capped by _check_tilt against the top score without any of them: the interview tilt and
# the profile judge's fit (Part of #6 and #15).
TILT_WEIGHTS = ("interview_like", "profile_fit")
_TILT_MAX_SHARE = 0.25
# The level tiers [live_role.tier_values] must give, each a value from 0 to 1, and no other.
LIVE_ROLE_TIERS = ("new_grad", "early_career", "swe1", "swe2", "open")
# The negative values of the other signals: (section, key, the weight it is multiplied by).
_OTHER_NEGATIVES = (("everify", "not_enrolled", "everify"), ("pay_level", "level_1", "pay_level"),
                    ("small", "weak_flag_value", "small"))


@dataclass(frozen=True, eq=False)  # eq=False: the dict fields are not hashable, identity hashing is enough
class RankerConfig:
    ranker: dict
    weights: dict
    hide: dict
    sections: dict[str, dict]  # every other table, keyed by signal name
    raw: bytes  # the file bytes

    def section(self, name: str) -> dict:
        if name not in self.sections:
            raise KeyError(f"[{name}] is not a section of the ranker config")
        return self.sections[name]


def _is_number(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _number(value: object, where: str) -> float:
    if not _is_number(value) or not math.isfinite(value):
        raise ValueError(f"{where} must be a finite number, got {value!r}")
    return float(value)


def _check_bottom_weights(data: dict) -> None:
    """A company a bottom signal hits must sort below every company it does not hit, so the bottom signal's points
    (weight times the size of its value) must exceed the most any other company can score: every other weight added
    together, plus the worst of the other negative signals (E-Verify not enrolled, level I pay, a weak size flag)."""
    w = data["weights"]
    positive = sum(v for name, v in w.items() if name not in BOTTOM_WEIGHTS)
    worst = sum(max(0.0, -_number(data[section][key], f"[{section}] {key}")) * w[weight]
                for section, key, weight in _OTHER_NEGATIVES)
    high = _number(data["staffing_risk"]["high"], "[staffing_risk] high")
    if high != -1.0:
        raise ValueError(f"[staffing_risk] high must be -1.0 (the full bottom push), got {high}")
    points = {"staffing_risk": w["staffing_risk"] * abs(high)}
    limit = positive + worst
    for name in BOTTOM_WEIGHTS:
        if points[name] <= limit:
            raise ValueError(f"[weights] {name} gives {points[name]} points at most, which must exceed {limit} (every "
                             f"other weight plus the worst other negative), or a hit company no longer sorts last")


def _worst_negative(data: dict) -> float:
    """The most the other negative signals can take off one company: E-Verify not enrolled, level I pay, a weak size
    flag."""
    w = data["weights"]
    return sum(max(0.0, -_number(data[section][key], f"[{section}] {key}")) * w[weight]
               for section, key, weight in _OTHER_NEGATIVES)


def _check_order_weights(data: dict) -> None:
    """His ranking rule (2026-12-21): a big company ranks above every company that is not big, and among companies
    equal on that, E-Verify or H-1B history comes next. So each order weight must exceed every weight after it in
    `ORDER_WEIGHTS` and every ordinary weight (all but the bottom push and the order weights), added together, plus
    the worst other negative: a company that has it, scored as low as it can go, still beats one that lacks it scored
    as high as it can go."""
    w = data["weights"]
    worst = _worst_negative(data)
    ordinary = sum(v for name, v in w.items() if name not in BOTTOM_WEIGHTS and name not in ORDER_WEIGHTS)
    for i, name in enumerate(ORDER_WEIGHTS):
        below = ordinary + sum(w[n] for n in ORDER_WEIGHTS[i + 1:]) + worst
        if w[name] <= below:
            raise ValueError(f"[weights] {name} is {w[name]:g}, which must exceed {below:g} (every weight below it "
                             f"plus the worst other negative), or a company without it could rank above one with it")


def _check_tilt(data: dict) -> None:
    """Each one-way lift (`TILT_WEIGHTS`) stays small: its weight is at most its `max_weight_share` of the top score,
    the sum of every other weight except the bottom push, the order weights and the lifts, and the share itself is
    above 0 and at most 0.25. The interview tilt's counts are whole numbers of at least 1; the profile fit's
    `max_age_days` is whole days from 1 to 365 and its `floor` a whole fit from 0 to 90."""
    section = data["interview_like"]
    for key in ("min_interview_companies", "min_matches", "confident_at"):
        _whole_at_least_one(section[key], f"[interview_like] {key}")
    days = data["profile_fit"]["max_age_days"]
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 365:
        raise ValueError(f"[profile_fit] max_age_days must be a whole number from 1 to 365, got {days!r}")
    floor = data["profile_fit"]["floor"]
    if not isinstance(floor, int) or isinstance(floor, bool) or not 0 <= floor <= 90:
        raise ValueError(f"[profile_fit] floor must be a whole number from 0 to 90, got {floor!r}")
    w = data["weights"]
    top = sum(v for name, v in w.items()
              if name not in BOTTOM_WEIGHTS and name not in TILT_WEIGHTS and name not in ORDER_WEIGHTS)
    for tilt in TILT_WEIGHTS:
        share = data[tilt]["max_weight_share"]
        if not _is_number(share) or not math.isfinite(share) or not 0 < share <= _TILT_MAX_SHARE:
            raise ValueError(f"[{tilt}] max_weight_share must be above 0 and at most {_TILT_MAX_SHARE}, "
                             f"got {share!r}")
        cap = share * top
        if w[tilt] > cap:
            raise ValueError(f"[weights] {tilt} is {w[tilt]:g}, above its cap of {cap:g} "
                             f"({share:g} of the top score {top:g}), so the tilt would no longer be small")


def _check_tier_values(section: dict) -> None:
    """[live_role.tier_values] is a table with a value from 0 to 1 for every level tier, and no unknown tier (a typo
    would otherwise fall back to level_role without a word)."""
    tiers = section["tier_values"]
    if not isinstance(tiers, dict):
        raise ValueError(f"[live_role] tier_values must be a table of level tiers, got {tiers!r}")
    for tier in LIVE_ROLE_TIERS:
        if tier not in tiers:
            raise KeyError(f"[live_role.tier_values] {tier} is missing")
    for tier, value in tiers.items():
        if tier not in LIVE_ROLE_TIERS:
            raise ValueError(f"[live_role.tier_values] {tier} is not a level tier (one of {LIVE_ROLE_TIERS})")
        if not 0 <= _number(value, f"[live_role.tier_values] {tier}") <= 1:
            raise ValueError(f"[live_role.tier_values] {tier} must be from 0 to 1, got {value!r}")


def _check_early_age(section: dict) -> None:
    """[live_role] early_career_max_age_days: whole days from 1 to 365."""
    days = section["early_career_max_age_days"]
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 365:
        raise ValueError(f"[live_role] early_career_max_age_days must be a whole number from 1 to 365, got {days!r}")


def _check_small(small: dict) -> None:
    """The size curve: `band_tops` are whole numbers of at least 1 that rise, the last one `max_headcount`, so every
    small size falls in a band; `band_values` hold one number per top, each above 0 and at most 1, never rising, so a
    bigger company never earns more than a smaller one."""
    tops, values = small["band_tops"], small["band_values"]
    if (not isinstance(tops, list) or not tops or any(not isinstance(t, int) or isinstance(t, bool) or t < 1
                                                      for t in tops)
            or any(a >= b for a, b in zip(tops, tops[1:])) or tops[-1] != small["max_headcount"]):
        raise ValueError(f"[small] band_tops must be rising whole numbers of at least 1 that end at max_headcount "
                         f"({small['max_headcount']!r}), got {tops!r}")
    if (not isinstance(values, list) or len(values) != len(tops)
            or any(not _is_number(v) or not math.isfinite(v) or not 0 < v <= 1 for v in values)
            or any(a < b for a, b in zip(values, values[1:]))):
        raise ValueError(f"[small] band_values must be one number per band top, each above 0 and at most 1, never "
                         f"rising, got {values!r}")


def _check_velocity(v: dict) -> None:
    """The hiring pace is one way: `values` are above 0 and at most 1, one per count in `min_roles`, never falling
    as the counts rise, so it only adds points and the bottom push needs no new negative. The counts are rising whole
    numbers of at least 1 and the window is a whole number of days of at least 1."""
    _whole_at_least_one(v["window_days"], "[hiring_velocity] window_days")
    counts, values = v["min_roles"], v["values"]
    if (not isinstance(counts, list) or not counts
            or any(not isinstance(c, int) or isinstance(c, bool) or c < 1 for c in counts)
            or any(a >= b for a, b in zip(counts, counts[1:]))):
        raise ValueError(f"[hiring_velocity] min_roles must be rising whole numbers of at least 1, got {counts!r}")
    if (not isinstance(values, list) or len(values) != len(counts)
            or any(not _is_number(x) or not math.isfinite(x) or not 0 < x <= 1 for x in values)
            or any(a > b for a, b in zip(values, values[1:]))):
        raise ValueError(f"[hiring_velocity] values must be one number per min_roles count, each above 0 and at most "
                         f"1, never falling, got {values!r}")


def _check_confidence(c: dict) -> None:
    factors = [_number(c[f"factor_{level}"], f"[confidence] factor_{level}") for level in ("high", "medium", "low")]
    if not all(0 < f <= 1 for f in factors):
        raise ValueError(f"[confidence] factors must be above 0 and at most 1, got {factors}")
    if not factors[0] >= factors[1] >= factors[2]:
        raise ValueError(f"[confidence] factor_high >= factor_medium >= factor_low is required, got {factors}")
    for key in ("rank_high_share", "rank_low_share"):
        if not 0 < _number(c[key], f"[confidence] {key}") < 1:
            raise ValueError(f"[confidence] {key} must be between 0 and 1, got {c[key]!r}")
    for key in ("reason_count", "evidence_old_days", "lca_pay_medium_filings"):
        if not isinstance(c[key], int) or isinstance(c[key], bool) or c[key] < 1:
            raise ValueError(f"[confidence] {key} must be a whole number of at least 1, got {c[key]!r}")


def _whole_at_least_one(value: object, where: str) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError(f"{where} must be a whole number of at least 1, got {value!r}")


def _check_ranker(data: dict) -> None:
    """Counts the ranker divides by or compares against: 0 would make lca_junior divide by zero and the funding
    window never open."""
    for key in ("size_check_top_n", "funding_window_months"):
        _whole_at_least_one(data["ranker"][key], f"[ranker] {key}")
    _whole_at_least_one(data["lca_junior"]["cap"], "[lca_junior] cap")


_HIDE_CONFIDENCES = ("confirmed", "estimate")
# The lowest bar the likely-large proxies may use: the LCA research's small employer files 1 to 25 a year.
_LIKELY_LARGE_MIN = 25


# His ranking rule (2026-12-21): small companies stay only with more than 10 people, so the tiny hide may never reach
# past 10.
_TINY_MAX = 10


def _check_hide(h: dict) -> None:
    """The `[hide]` section. `tiny_at_most` (the only size hide since 2026-12-21) is a whole number from 0 to 10, read
    only on confirmed or estimated evidence (`size_confidences`). The size line and the likely-big bars feed the `big`
    signal: `size_over` is at least 300 (#9's line), each bar at least 25 open roles or software H-1B filings in a
    year (a lower bar would call small companies big). The giants list is checked by its own loader (giants.py)."""
    tiny = h["tiny_at_most"]
    if not isinstance(tiny, int) or isinstance(tiny, bool) or not 0 <= tiny <= _TINY_MAX:
        raise ValueError(f"[hide] tiny_at_most must be a whole number from 0 to {_TINY_MAX}, got {tiny!r}")
    over = h["size_over"]
    if not isinstance(over, int) or isinstance(over, bool) or over < 300:
        raise ValueError(f"[hide] size_over must be a whole number of at least 300, got {over!r}")
    conf = h["size_confidences"]
    if not isinstance(conf, list) or not all(isinstance(c, str) and c in _HIDE_CONFIDENCES for c in conf):
        raise ValueError(f"[hide] size_confidences must be a list of {_HIDE_CONFIDENCES}, got {conf!r}")
    for key in ("likely_large_open_roles", "likely_large_lca_software"):
        bar = h[key]
        if not isinstance(bar, int) or isinstance(bar, bool) or bar < _LIKELY_LARGE_MIN:
            raise ValueError(f"[hide] {key} must be a whole number of at least {_LIKELY_LARGE_MIN} (a lower bar "
                             f"would call small companies big), got {bar!r}")


def load_ranker_config(path: Path = CONFIG_PATH) -> RankerConfig:
    path = Path(path)
    raw = path.read_bytes()
    data = tomllib.loads(raw.decode("utf-8"))
    for section, keys in REQUIRED.items():
        if section not in data:
            raise KeyError(f"[{section}] is missing from {path.name}")
        for key in keys:
            if key not in data[section]:
                raise KeyError(f"[{section}] {key} is missing from {path.name}")
    weights = data["weights"]
    for name, w in weights.items():
        if not _is_number(w) or not math.isfinite(w) or w < 0 or (w == 0 and name not in ZERO_WEIGHT_OK):
            raise ValueError(f"[weights] {name} must be a finite number above 0, got {w!r}")
    _check_bottom_weights(data)
    _check_tilt(data)
    _check_order_weights(data)
    _check_small(data["small"])
    _check_velocity(data["hiring_velocity"])
    _check_confidence(data["confidence"])
    _check_tier_values(data["live_role"])
    _check_early_age(data["live_role"])
    _check_hide(data["hide"])
    _check_ranker(data)
    others = {k: v for k, v in data.items() if k not in ("ranker", "weights", "hide")}
    return RankerConfig(ranker=data["ranker"], weights=weights, hide=data["hide"], sections=others, raw=raw)


@functools.lru_cache(maxsize=1)
def default_ranker_config() -> RankerConfig:
    """The shipped config, loaded once."""
    return load_ranker_config()
