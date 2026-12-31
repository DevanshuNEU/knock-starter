"""Whether a multi-page read should stop paging: its site's share of the run is spent (#337).

`[ats_budget_s]` stops a slow site's boards from starting once its share of a run is spent (#329), but a board already
started kept paging: one iCIMS board is up to 30 pages at 5 s a page (robots.txt), and 7 of them held run 24623 open
for 592 s after every other site was done. The fan-out sets `until(stop)` around each board's list on the thread that
reads it, and a reader that pages asks `out_of_time()` before each page after the first; when it is true it keeps
what it read as a partial ok that closes nothing. Outside a fan-out nothing stops a read.
"""
from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable, Iterator

__all__ = ["until", "out_of_time", "SHARE_SPENT"]

SHARE_SPENT = "the site's share of the run was spent"

_local = threading.local()


@contextlib.contextmanager
def until(stop: Callable[[], bool]) -> Iterator[None]:
    """Inside the block, `out_of_time()` on this thread asks `stop`."""
    before = getattr(_local, "stop", None)
    _local.stop = stop
    try:
        yield
    finally:
        _local.stop = before


def out_of_time() -> bool:
    stop = getattr(_local, "stop", None)
    return bool(stop is not None and stop())
