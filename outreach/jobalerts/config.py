"""The alert reader's numbers (`config.toml` next to this file)."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

__all__ = ["AlertConfig", "load_alert_config", "CONFIG_PATH"]

CONFIG_PATH = Path(__file__).resolve().parent / "config.toml"


@dataclass(frozen=True)
class AlertConfig:
    top: int = 30
    window_days: int = 90
    first_read_days: int = 3
    slice_days: int = 3
    overlap_hours: int = 48
    slices_per_run: int = 6


def load_alert_config(path: Path = CONFIG_PATH) -> AlertConfig:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    known = set(AlertConfig.__dataclass_fields__)
    unknown = sorted(set(raw) - known)
    if unknown:
        raise ValueError(f"unknown keys in {path.name}: {', '.join(unknown)}")
    cfg = AlertConfig(**raw)
    for name in ("top", "window_days", "first_read_days", "slice_days", "overlap_hours", "slices_per_run"):
        if not isinstance(getattr(cfg, name), int) or getattr(cfg, name) < 1:
            raise ValueError(f"{name} in {path.name} must be a whole number of at least 1")
    return cfg
