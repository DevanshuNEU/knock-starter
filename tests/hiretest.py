"""A made-up hiring system, free mail domain and booking tool for the calls tests: tests use example addresses only, so the real
hiring systems' domains (applytojob.com, Greenhouse and the rest) are stood in for by `hire.example`."""
from unittest import mock

from outreach.interviews import calls, change_signals, signals

HIRE = "hire.example"  # a hiring system, like applytojob.com
FREE = "freemail.example"  # free mail, like gmail.com
BOOK = "book.example"  # a booking tool, like Calendly


def use_made_up_domains(case) -> None:
    """Treat `hire.example` as a hiring system, `freemail.example` as free mail and `book.example` as a booking tool
    for this test."""
    for patch in (mock.patch.object(signals, "ATS_DOMAINS", (*signals.ATS_DOMAINS, HIRE)),
                  mock.patch.object(calls, "FREE_MAIL", calls.FREE_MAIL | {FREE}),
                  mock.patch.object(calls, "SYSTEMS", (*calls.SYSTEMS, BOOK)),
                  mock.patch.object(change_signals, "BOOKING_DOMAINS", (*change_signals.BOOKING_DOMAINS, BOOK))):
        patch.start()
        case.addCleanup(patch.stop)
