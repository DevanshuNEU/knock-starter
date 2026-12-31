"""What in one mail message says a call is coming (Dec 21, "Knock catches new calls by itself"). Pure functions over a
`MessageMeta`: no store, no network.

Three kinds of mail count:

- `ats_next_steps`: a hiring system's email (JazzHR's applytojob.com, Greenhouse, Lever, Ashby, Workday, Gem and the
  rest in `ATS_DOMAINS`) that moves him on: next steps, an interview, an assessment, a time to book. A receipt ("we
  received your application") and a rejection never count.
- `calendar_booked` and `calendar_invite`: a booking or an invite ("Appointment booked: ...", "Invitation: ...",
  "Interview confirmed: ..."), whoever sends it. A calendar mail that names nothing about hiring counts only when the
  caller ties it to a company he is working (`named_hiring` says which).
- `slot_picked`: his own reply in a thread that names exactly one date and time in his own words (the quoted mail
  below his text is cut off first), and does not turn the time down.

The date and time are read where the mail states them (`find_times`): the calendar form "Mon Dec 28, 2026 11:30am -
11:50am (EST)" and the written form "Tuesday, December 22 at 11:00 AM ET". A missing zone is New York's, a missing
year is the next such date on or after the mail (two weeks of grace), and a weekday that does not fit the date drops
the match rather than guess.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parseaddr
from zoneinfo import ZoneInfo

from outreach.sending.mail import MessageMeta

__all__ = ["Signal", "CallTime", "ATS_DOMAINS", "detect", "find_times", "own_words", "sender_domain", "is_ats",
           "KINDS"]

NY = ZoneInfo("America/New_York")
KINDS = ("ats_next_steps", "calendar_booked", "calendar_invite", "slot_picked")

# Hiring systems: the sender's domain, or any subdomain of it.
ATS_DOMAINS = ("applytojob.com", "jazzhr.com", "greenhouse.io", "greenhouse-mail.io", "lever.co", "ashbyhq.com",
               "ashby.io", "myworkday.com", "myworkdayjobs.com", "workday.com", "gem.com", "workablemail.com",
               "workable.com", "smartrecruiters.com", "smartrecruitersmail.com", "jobvite.com", "icims.com",
               "breezy.hr", "recruitee.com", "bamboohr.com", "teamtailor.com", "teamtailor-mail.com", "rippling.com",
               "pinpointhq.com", "goodtime.io", "modernloop.io", "dover.com", "wellfound.com", "paradox.ai")

_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                       "dec"), start=1)}
_WEEKDAYS = {d: i for i, d in enumerate(("mon", "tue", "wed", "thu", "fri", "sat", "sun"))}
_ZONES = (("eastern", "America/New_York"), ("et", "America/New_York"), ("est", "America/New_York"),
          ("edt", "America/New_York"), ("central", "America/Chicago"), ("ct", "America/Chicago"),
          ("cst", "America/Chicago"), ("cdt", "America/Chicago"), ("mountain", "America/Denver"),
          ("mt", "America/Denver"), ("mst", "America/Denver"), ("mdt", "America/Denver"),
          ("pacific", "America/Los_Angeles"), ("pt", "America/Los_Angeles"), ("pst", "America/Los_Angeles"),
          ("pdt", "America/Los_Angeles"), ("utc", "UTC"), ("gmt", "UTC"))

_WD = r"(?P<wd>mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s+"
_MON = r"(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?"
_DASH = r"\s*(?:-|\u2013|\u2014|to)\s*"
_SEP = r"\s*(?:,|at|@|⋅|·)?\s*"
_ZONE_WORD = r"eastern|pacific|central|mountain|et|est|edt|pt|pst|pdt|ct|cst|cdt|mt|mst|mdt|utc|gmt"
# "(Eastern Time - New York)" in brackets, or a bare "ET" right after the time.
_ZONE = (r"(?:\s*\(\s*(?P<zone>" + _ZONE_WORD + r")\b[^)\n]{0,40}\)|\s*(?P<zone2>" + _ZONE_WORD + r")\b)?")
# "Mon Dec 28, 2026 11:30am - 11:50am (EST)": a calendar's range, the year always given.
_RANGE = re.compile(r"\b" + _WD + _MON + r",?\s+(?P<year>\d{4})" + _SEP
                    + r"(?P<h1>\d{1,2})(?::(?P<m1>\d{2}))?\s*(?P<ap1>am|pm)?" + _DASH
                    + r"(?P<h2>\d{1,2})(?::(?P<m2>\d{2}))?\s*(?P<ap2>am|pm)" + _ZONE, re.I)
# "Tuesday, December 22 at 11:00 AM ET": one time, the weekday and year optional.
_ONE = re.compile(r"\b(?:" + _WD + r")?" + _MON + r"(?:,?\s+(?P<year>\d{4}))?" + _SEP
                  + r"(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>a\.?m\.?|p\.?m\.?)" + _ZONE, re.I)

_CAL_SUBJECT = re.compile(r"^\s*(?:(?P<booked>appointment booked|appointment confirmed|interview confirmed|"
                          r"interview scheduled|interview confirmation|meeting confirmed|meeting booked|confirmed|"
                          r"scheduled)|(?:updated )?invitation|new event)\s*:", re.I)
_HIRING = re.compile(r"\b(?:interview\w*|candidate|recruit\w*|screen(?:ing)?|hiring|role you applied|applied to|"
                     r"talent|intro(?:duction)? call|phone screen)\b", re.I)
_NEXT = re.compile(r"next steps?|move you forward|moving you forward|interview|phone screen|screening|schedule|"
                   r"availability|assessment|speak with|connect with|chat with|meet with|conversation|time slot",
                   re.I)
_NO = re.compile(r"unfortunately|regret|not (?:to )?(?:be )?mov(?:e|ing) forward|(?:move|moving|proceed|proceeding) "
                 r"forward with other|other candidates|not been selected|not selected|been filled|no longer "
                 r"(?:being )?consider|unable to (?:consider|move|offer)|decided not to|pursue other|different "
                 r"direction|have filled|no longer (?:hiring|interviewing|accepting)|not (?:be )?able to consider",
                 re.I)
# A receipt for an application ("we received your application, we will be in touch if it fits") is no call, even when
# it mentions interviews, unless it also says plainly that they are moving him on.
_RECEIPT = re.compile(r"received your (?:application|resume)|application (?:has been|was) received|thank(?:s| you) for "
                      r"(?:taking the time to )?(?:apply|applying|submitting your application)|(?:reach out|be in "
                      r"touch|contact you)[^.]{0,40}\bif\b|\bif (?:your|you|selected|this)[^.]{0,80}\b(?:match|fit|"
                      r"align|selected|contact|reach)", re.I)
# Words that say they are moving him on. "Next steps" counts only in the subject: a receipt promises next steps too.
_FORWARD = re.compile(r"mov(?:e|ing) you forward|invite you to (?:an?|the|our|interview|schedule|speak|chat|meet|"
                      r"complete)|like (?:for you )?to (?:invite|schedule|move|connect|speak|chat|meet|set up)|"
                      r"(?:schedule|pick|book|choose) a time|time slot|your availability", re.I)
_NEXT_SUBJECT = re.compile(r"next steps?\b", re.I)
_TURN_DOWN = re.compile(r"n't work|not work|not available|unavailable|can't make|cannot make|can not make|"
                        r"won't be able|will not be able|not free|doesn't suit|does not suit", re.I)
# Where his own text ends and the mail he answers begins.
_QUOTE = re.compile(r"\bOn\s[^\n]{4,160}?\bwrote:|\bFrom:\s|-{3,}\s*Original Message|_{8,}|^\s*>", re.I | re.M)
_REPLY = re.compile(r"^\s*(?:re|aw|sv)\s*:", re.I)
_GENERIC_NAMES = {"", "recruiting", "recruiting team", "talent", "talent team", "talent acquisition", "careers",
                  "no-reply", "noreply", "no reply", "notifications", "greenhouse", "lever", "ashby", "workday",
                  "jazzhr", "gem", "hiring team", "the hiring team", "people team", "jobs", "workable", "rippling"}
_SLUGS = (("greenhouse", re.compile(r"(?:boards|job-boards)\.greenhouse\.io/([a-z0-9_-]+)", re.I)),
          ("lever", re.compile(r"jobs\.lever\.co/([a-z0-9_.-]+)", re.I)),
          ("ashby", re.compile(r"jobs\.ashbyhq\.com/([a-z0-9_.%-]+)", re.I)),
          ("jazzhr", re.compile(r"\b([a-z0-9-]+)\.applytojob\.com", re.I)),
          ("workday", re.compile(r"\b([a-z0-9-]+)\.wd\d+\.myworkdayjobs\.com", re.I)),
          ("breezy", re.compile(r"\b([a-z0-9-]+)\.breezy\.hr", re.I)),
          ("workable", re.compile(r"apply\.workable\.com/([a-z0-9-]+)", re.I)))


@dataclass(frozen=True)
class CallTime:
    at: datetime  # UTC
    minutes: int | None


@dataclass(frozen=True)
class Signal:
    kind: str
    call: CallTime | None
    domain: str  # the sender's domain, lower case ('' when it has none)
    hints: tuple[str, ...]  # company names the mail names: the hiring system's sender name, the subject's lead
    slugs: tuple[tuple[str, str], ...]  # (ats, board token) from links in the text
    named_hiring: bool  # the mail names an interview, a candidate, a recruiter or hiring

    @property
    def ats(self) -> bool:
        return self.kind == "ats_next_steps" or is_ats(self.domain)


def sender_domain(from_addr: str) -> str:
    address = parseaddr(from_addr or "")[1].strip().lower()
    return address.rpartition("@")[2] if "@" in address else ""


def is_ats(domain: str) -> bool:
    return any(domain == d or domain.endswith("." + d) for d in ATS_DOMAINS)


def own_words(text: str) -> str:
    """His own text in a reply: everything before the first quote marker."""
    found = _QUOTE.search(text or "")
    return (text or "")[:found.start()] if found else (text or "")


def _zone(word: str | None) -> ZoneInfo:
    w = (word or "").lower()
    for key, name in _ZONES:
        if w == key:
            return ZoneInfo(name)
    return NY


def _hour(h: str, m: str | None, ap: str | None) -> time | None:
    hour, minute = int(h), int(m or 0)
    if ap:
        pm = ap.lower().startswith("p")
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if pm else 0)
    if hour > 23 or minute > 59:
        return None
    return time(hour, minute)


def _day(g: dict, ref: date) -> date | None:
    month, day = _MONTHS[g["mon"][:3].lower()], int(g["day"])
    try:
        if g.get("year"):
            on = date(int(g["year"]), month, day)
        else:
            on = date(ref.year, month, day)
            if on < ref - timedelta(days=14):
                on = date(ref.year + 1, month, day)
    except ValueError:
        return None
    if g.get("wd") and _WEEKDAYS[g["wd"][:3].lower()] != on.weekday():
        return None
    return on


def find_times(text: str, mail_at: datetime) -> list[CallTime]:
    """Every date and time `text` states, in the order written, each once. `mail_at` dates a time with no year."""
    ref = mail_at.astimezone(NY).date()
    found: list[CallTime] = []
    taken: list[tuple[int, int]] = []
    for m in _RANGE.finditer(text or ""):
        g = m.groupdict()
        on = _day(g, ref)
        start = _hour(g["h1"], g["m1"], g["ap1"] or g["ap2"])
        end = _hour(g["h2"], g["m2"], g["ap2"])
        if on is None or start is None or end is None:
            continue
        zone = _zone(g["zone"] or g["zone2"])
        begin = datetime.combine(on, start, zone)
        finish = datetime.combine(on, end, zone)
        minutes = int((finish - begin).total_seconds() // 60)
        found.append(CallTime(begin.astimezone(timezone.utc), minutes if 0 < minutes <= 600 else None))
        taken.append(m.span())
    for m in _ONE.finditer(text or ""):
        if any(a <= m.start() < b for a, b in taken):
            continue
        g = m.groupdict()
        on = _day(g, ref)
        at = _hour(g["h"], g["m"], g["ap"].replace(".", ""))
        if on is None or at is None:
            continue
        found.append(CallTime(datetime.combine(on, at, _zone(g["zone"] or g["zone2"])).astimezone(timezone.utc), None))
    seen: set[datetime] = set()
    out = []
    for t in found:
        if t.at not in seen:
            seen.add(t.at)
            out.append(t)
    return out


def _hints(meta: MessageMeta) -> tuple[str, ...]:
    out: list[str] = []
    name = re.sub(r"\s+via\s+.*$", "", parseaddr(meta.from_addr or "")[0].strip(), flags=re.I).strip()
    if name.lower() not in _GENERIC_NAMES:
        out.append(name)
    lead = re.split(r"\s+[-|:]\s+|\s+\u2013\s+", (meta.subject or "").strip(), maxsplit=1)[0].strip()
    if lead and lead != (meta.subject or "").strip() and 2 <= len(lead) <= 60 and lead.lower() not in _GENERIC_NAMES:
        out.append(lead)
    return tuple(dict.fromkeys(out))


def _slugs(text: str) -> tuple[tuple[str, str], ...]:
    return tuple(dict.fromkeys((ats, m.group(1).lower()) for ats, rx in _SLUGS for m in rx.finditer(text or "")))


def _mail_at(meta: MessageMeta) -> datetime:
    return datetime.fromtimestamp(meta.internal_ms / 1000, tz=timezone.utc)


def detect(meta: MessageMeta, *, own: bool) -> Signal | None:
    """The call `meta` says is coming, or None. `own`: he sent it (read from his Sent)."""
    subject, body = meta.subject or "", meta.snippet or ""
    domain = sender_domain(meta.from_addr)
    at = _mail_at(meta)
    if own:
        if not _REPLY.search(subject):
            return None
        words = own_words(body)
        times = find_times(words, at)
        if len(times) != 1 or _TURN_DOWN.search(words):
            return None
        return Signal("slot_picked", times[0], domain, (), (), bool(_HIRING.search(words)))
    text = f"{subject}\n{body}"
    cal = _CAL_SUBJECT.search(subject)
    if cal and not _REPLY.search(subject):
        times = find_times(subject, at) or find_times(body, at)
        if not times:
            return None
        kind = "calendar_booked" if cal.group("booked") else "calendar_invite"
        return Signal(kind, times[0], domain, _hints(meta) if is_ats(domain) else (), _slugs(text),
                      bool(_HIRING.search(text)))
    if is_ats(domain):
        if _NO.search(text) or not _NEXT.search(text) or (_RECEIPT.search(text) and not (_FORWARD.search(text) or _NEXT_SUBJECT.search(subject))):
            return None
        times = find_times(text, at)
        return Signal("ats_next_steps", times[0] if len(times) == 1 else None, domain, _hints(meta), _slugs(text),
                      True)
    return None
