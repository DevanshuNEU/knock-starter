"""A connectivity blip: DNS lookups failing on unrelated sites at once (2026-12-22).

On 2026-12-22 at 18:26:23 UTC one tick wrote DNS errors ("nodename nor servname provided, or not known") for 23
boards on Greenhouse, Ashby, Lever, Workable, Rippling, JazzHR, Oracle and Workday in the same second. Seven of those
boards had read well before and read well again on the next try. The Mac lost its resolver for a moment; no site was
down. Written as error reads, those boards counted as out on Today and moved toward Needs you.

So the tick holds its DNS errors to the end, as it holds every error, and asks this module which of them are a blip:
DNS failures of list reads on at least `BLIP_SITES` different sites within `BLIP_WINDOW_S` seconds of each other. A
site is the host's last two labels (`api.lever.co` and `jobs.lever.co` are one site), so many boards on one site
never make a blip on their own. Greenhouse's EU host has no DNS record at all (2026-11-13): its failure is how a gone
Greenhouse board ends (`greenhouse.py`), so it never counts toward a blip and is never deferred as one.

The tick defers a blip's boards with no read written and no streak change, to one re-check after `defer_s` plus a
jitter of up to `defer_s` (so the re-checks do not all land on one host in the same second). The re-check is an
ordinary read through the polite client: host spacing, the breaker and a paused site's Retry-After all hold. A board
that fails it on its own is written as the error it is.
"""
from __future__ import annotations

import re
import zlib
from collections.abc import Sequence
from datetime import datetime, timezone

from outreach.store.timefmt import ISO_FMT

__all__ = ["BLIP_SITES", "BLIP_WINDOW_S", "dns_site", "blip_members", "jitter_s"]

BLIP_SITES = 3
BLIP_WINDOW_S = 120
_DNS = re.compile(r"\[errno (?:8|-2|-3|-5|11001|11004)\]|nodename nor servname|name or service not known"
                  r"|temporary failure in name resolution|getaddrinfo failed", re.IGNORECASE)
_HOST = re.compile(r"https?://([^/:?#\s]+)", re.IGNORECASE)
# A host with no DNS record by design: a failure there is an answer about the board, not about the network.
_NO_DNS_HOSTS = frozenset({"boards-api.eu.greenhouse.io"})


def dns_site(error: str) -> str | None:
    """The site whose DNS lookup failed in a read's error, or None when the error is anything else."""
    text = error or ""
    if not text.startswith("fetch failed: network") or not _DNS.search(text):
        return None
    found = _HOST.search(text)
    if found is None:
        return None
    host = found.group(1).lower().rstrip(".")
    if host in _NO_DNS_HOSTS:
        return None
    return ".".join(host.split(".")[-2:])


def _seconds(at: str) -> float:
    return datetime.strptime(at, ISO_FMT).replace(tzinfo=timezone.utc).timestamp()


def blip_members(failures: Sequence[tuple[str, str]]) -> set[int]:
    """The indexes of `failures` (each `(at, site)`, `at` canonical UTC) that belong to a blip: within
    `BLIP_WINDOW_S` of at least `BLIP_SITES` different sites' failures, its own included."""
    times = [_seconds(at) for at, _ in failures]
    members: set[int] = set()
    for i, t in enumerate(times):
        near = [j for j, u in enumerate(times) if abs(u - t) <= BLIP_WINDOW_S]
        if len({failures[j][1] for j in near}) >= BLIP_SITES:
            members.update(near)
    return members


def jitter_s(board_id: int, now: str, span_s: int) -> int:
    """A spread of 0 to `span_s - 1` seconds, the same for the same board and time (so a test can know it)."""
    return zlib.crc32(f"{board_id}:{now}".encode()) % max(1, span_s)
