"""What in one mail message says a call is cancelled or moved (Dec 22, the acme.example miss). Pure functions over a
`MessageMeta`: no store, no network. `changes` ties what this finds to the call Knock holds for one company.

Four kinds of mail count:

- `calendar`: a calendar notice whose subject says the event is off ("Canceled event: ...", "Canceled: ...", "Event
  canceled: ...") or changed ("Updated invitation: ...", "Rescheduled: ..."), whoever sends it.
- `booking`: the same notice from a booking tool or a hiring system (Calendly, cal.com, GoodTime, Greenhouse and the
  rest), or a notice whose subject says "your interview has been cancelled" or "has been rescheduled".
- `their_reply`: a person's mail whose own words (the quoted mail below is cut off first) cancel a call ("I'd prefer
  to cancel today's call") or move it ("can we reschedule", "push our call to"). A cancel needs a call word in the same
  sentence, and a sentence that says "if you need to cancel" or "no need to cancel" never counts.
- `his_reply`: his own reply (from his Sent) whose own words name a time. Whether that moves a call depends on the call
  Knock holds there, so `changes` decides; this only reads the times and whether he wrote move words.

Times are read the way `signals.find_times` reads them, plus a booking tool's "11:00am - Tuesday, December 22, 2026".
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from outreach.interviews import signals as sig
from outreach.sending.mail import MessageMeta

__all__ = ["Change", "BOOKING_DOMAINS", "SOURCES", "detect_change", "find_times"]

SOURCES = ("their_reply", "calendar", "booking", "his_reply")
# Booking tools send for every company, like calendar systems; a hiring system (`signals.ATS_DOMAINS`) counts too.
BOOKING_DOMAINS = ("calendly.com", "cal.com", "savvycal.com", "goodtime.io", "modernloop.io", "youcanbook.me",
                   "acuityscheduling.com", "zcal.co", "chilipiper.com", "doodle.com", "reclaim.ai", "motion.dev")

_OFF = r"(?:cancel+ed|canceled)"
_CAL_CANCEL = re.compile(r"^\s*(?:" + _OFF + r"(?:\s+(?:event|invitation|meeting|interview|appointment|booking|call))?"
                         r"|(?:event|invitation|meeting|interview|appointment|booking|call)\s+" + _OFF + r")"
                         r"(?:\s+with\s+note)?\s*:", re.I)
_CAL_MOVE = re.compile(r"^\s*(?:updated\s+invitation|updated\s+event|updated|rescheduled|"
                       r"(?:event|invitation|meeting|interview|appointment|booking|call)\s+(?:rescheduled|updated|"
                       r"changed|moved)|new\s+time(?:\s+proposed)?)(?:\s+with\s+note)?\s*:", re.I)
_SUBJECT_CANCEL = re.compile(r"\b(?:has\s+been|was|is\s+now|got)\s+" + _OFF + r"\b", re.I)
_SUBJECT_MOVE = re.compile(r"\b(?:has\s+been|was)\s+(?:rescheduled|moved)\b", re.I)

# A call word: what a cancel must name in the same sentence.
_CALL = r"(?:call|interview|meeting|chat|conversation|screen(?:ing)?|appointment|session|sync|catch[- ]up)"
_CANCEL_VERB = re.compile(r"\b(?:cancel(?:l?ed|l?ing|s)?|call(?:ing)?\s+off|scrap\w*)\b", re.I)
_CALL_WORD = re.compile(r"\b" + _CALL + r"s?\b", re.I)
_MOVE_WORDS = re.compile(r"\b(?:reschedul\w*|postpon\w*|push(?:ed|ing)?\s+(?:back|out|it|our|the|this|that)\b|"
                         r"mov(?:e|ed|ing)\s+(?:our|the|it|this|that|today's|tomorrow's|your)\b[^.?!]{0,40}?\b(?:"
                         + _CALL + r"|to|later|earlier)\b|(?:another|a\s+different|a\s+new|a\s+later|an\s+earlier)\s+"
                         r"(?:time|day|date|slot)|bump\w*\s+(?:our|the|it|this))", re.I)
# Sentences that talk about cancelling without doing it: a condition before the verb, a negation, a booking footer.
_NOT_DOING = re.compile(r"\b(?:if|in\s+case|should|whenever)\b[^.?!]{0,40}?\b(?:cancel|call\s+off|reschedul|postpon|move|"
                        r"push|change)|\bno\s+need\s+to\b|\b(?:don't|do\s+not|won't|will\s+not|not\s+going\s+to|"
                        r"never|didn't|did\s+not|without)\s+(?:need\s+to\s+|have\s+to\s+)?(?:cancel|call\s+off|reschedul|"
                        r"postpon|move|push)|\b(?:cancel|reschedule)\s*(?:or|and|/)\s*(?:cancel|reschedule)\b|"
                        r"\bneed\s+to\s+make\s+changes\b", re.I)
_SENTENCE = re.compile(r"[^.!?]+[.!?]?")
_TIME_FIRST = re.compile(r"\b(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>am|pm)\s*(?:-|\u2013|,|on)\s*" + sig._WD
                         + sig._MON + r"(?:,?\s+(?P<year>\d{4}))?" + sig._ZONE, re.I)


@dataclass(frozen=True)
class Change:
    kind: str  # cancel or move; his_reply carries move only when he wrote move words, else `times` decide
    source: str  # their_reply, calendar, booking, his_reply
    times: tuple[sig.CallTime, ...]  # every time the mail states, in order: an old one, a new one, or both
    domain: str
    hints: tuple[str, ...]
    slugs: tuple[tuple[str, str], ...]
    named_hiring: bool
    move_words: bool  # the words say the call moves (his reply may name a new time without them)


def find_times(text: str, mail_at: datetime) -> list[sig.CallTime]:
    """`signals.find_times`, then a booking tool's time-first form ("11:00am - Tuesday, December 22, 2026")."""
    found = list(sig.find_times(text, mail_at))
    seen = {t.at for t in found}
    ref = mail_at.astimezone(sig.NY).date()
    for m in _TIME_FIRST.finditer(text or ""):
        g = m.groupdict()
        on = sig._day(g, ref)
        at = sig._hour(g["h"], g["m"], g["ap"])
        if on is None or at is None:
            continue
        moment = datetime.combine(on, at, sig._zone(g["zone"] or g["zone2"])).astimezone(timezone.utc)
        if moment not in seen:
            seen.add(moment)
            found.append(sig.CallTime(moment, None))
    return found


def _says(rx: re.Pattern, words: str, *, call_word: bool) -> bool:
    """A sentence of `words` matches `rx` (and names a call when `call_word`), and is not a condition or negation."""
    for s in _SENTENCE.findall(words):
        if rx.search(s) and (not call_word or _CALL_WORD.search(s)) and not _NOT_DOING.search(s):
            return True
    return False


def _booking(domain: str) -> bool:
    return sig.is_ats(domain) or any(domain == d or domain.endswith("." + d) for d in BOOKING_DOMAINS)


def detect_change(meta: MessageMeta, *, own: bool) -> Change | None:
    """The cancel or move `meta` says, or None. `own`: he sent it (read from his Sent)."""
    subject, body = meta.subject or "", meta.snippet or ""
    domain = sig.sender_domain(meta.from_addr)
    at = sig._mail_at(meta)
    text = f"{subject}\n{body}"
    hiring = bool(sig._HIRING.search(text))
    if own:
        if not sig._REPLY.search(subject):
            return None
        words = sig.own_words(body)
        times = tuple(find_times(words, at))
        if not times and not _says(_MOVE_WORDS, words, call_word=False):
            return None
        moving = _says(_MOVE_WORDS, words, call_word=False)
        return Change("move", "his_reply", times, domain, (), (), hiring, moving)
    reply = bool(sig._REPLY.search(subject))
    if not reply:
        cancel = _CAL_CANCEL.search(subject) or _SUBJECT_CANCEL.search(subject)
        move = _CAL_MOVE.search(subject) or _SUBJECT_MOVE.search(subject)
        if cancel or move:
            source = "booking" if _booking(domain) or not (_CAL_CANCEL.search(subject) or _CAL_MOVE.search(subject)) \
                else "calendar"
            times = tuple(find_times(subject, at)) or tuple(find_times(body, at))
            hints = sig._hints(meta) if sig.is_ats(domain) else ()
            return Change("cancel" if cancel else "move", source, times, domain, hints, sig._slugs(text), hiring,
                          not cancel)
    if not reply and sig._CAL_SUBJECT.search(subject):
        return None  # a booking or an invite: a call coming, which `signals` reads
    words = sig.own_words(body)
    if _says(_CANCEL_VERB, words, call_word=True):
        return Change("cancel", "their_reply", tuple(find_times(words, at)), domain,
                      sig._hints(meta) if sig.is_ats(domain) else (), sig._slugs(text), hiring, False)
    if _says(_MOVE_WORDS, words, call_word=False):
        return Change("move", "their_reply", tuple(find_times(words, at)), domain,
                      sig._hints(meta) if sig.is_ats(domain) else (), sig._slugs(text), hiring, True)
    return None
