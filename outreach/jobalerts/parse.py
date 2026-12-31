"""Workday job alert emails as jobs: title, place, requisition id and link, from the email alone (no request).

Workday's job alert format is not verified against a real alert yet: this parser is tolerant on purpose, and the
first real alerts must be checked against it. What it relies on, from Workday's own job links:

- A job link is `https://<tenant>.<wdN>.myworkdayjobs.com/[<locale>/]<site>/job/<place>/<title>_<req>` (the form
  the list API's `externalPath` gives), or the same with `/details/<title>_<req>` and no place, or
  `https://<wdN>.myworkdaysite.com/[<locale>/]recruiting/<tenant>/<site>/job/...`. The query string is dropped.
- A link a mail system wrapped (Microsoft Safe Links, a click tracker) carries the real one in its query string;
  it is unwrapped, so a wrapped link counts the same.
- The title is the link's own text when that is a title, else read from the address (`Senior-Engineer_R123` is
  "Senior Engineer"); the place is the line under the title when that reads as a place, else read from the address.

An email is a Workday alert when it comes from a Workday sender domain (`myworkday.com` and the rest of
`WORKDAY_DOMAINS`), or reads as a job alert and links Workday jobs. One that is from Workday and reads as an alert but
names no job Knock can read is `unparsed`: counted and shown, never dropped. Anything else is `not_alert`.

Pure: text in, jobs out.
"""
from __future__ import annotations

import html
import re
import urllib.parse
from dataclasses import dataclass
from email import message_from_string, policy
from email.message import Message
from email.utils import parseaddr
from html.parser import HTMLParser
from typing import Literal

from outreach.crawl.ats.workday import _valid_path
from outreach.crawl.daily.readers import workday_place

__all__ = ["AlertJob", "ParsedAlert", "WORKDAY_DOMAINS", "parse_alert", "workday_link", "is_workday_sender",
           "looks_like_alert", "is_receipt"]

# Where Workday sends its mail from (a tenant's alerts come from `<tenant>@myworkday.com`).
WORKDAY_DOMAINS = ("myworkday.com", "workday.com", "myworkdayjobs.com", "myworkdaysite.com")
_ALERT_WORDS = re.compile(
    r"job alert|jobs? (?:for you|matching|that match)|new jobs?\b|recommended jobs?|saved search|jobs you might|"
    r"new (?:job )?(?:openings|opportunities|postings)", re.IGNORECASE)
# A subject that thanks him for applying or says an application arrived: a receipt, never an alert, whatever its footer
# says about new jobs (Dec 22: two real Workday receipts read as alerts Knock could not read).
_RECEIPT_WORDS = re.compile(
    r"thank you for (?:your interest|applying|your application)|application (?:has been |was )?received|"
    r"received your application|your application (?:to|for|has|was)", re.IGNORECASE)
# Link texts that are buttons, not titles.
_NOT_TITLES = re.compile(
    r"^(?:view(?: the)?(?: job| details| more| posting| all(?: jobs)?)?|apply(?: now)?|learn more|see (?:job|more|details)|"
    r"read more|more|details|click here|here|open|job details|view job details|unsubscribe|manage .*)$", re.IGNORECASE)
_TENANT_HOST = re.compile(r"(?P<tenant>[a-z0-9-]+)\.(?P<wd>wd\d+)\.myworkdayjobs\.com")
_SITE_HOST = re.compile(r"(?P<wd>wd\d+)\.myworkdaysite\.com")
_LOCALE = re.compile(r"[a-z]{2}(?:[-_][A-Za-z]{2})?")
_URL = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)
_SPACE = re.compile(r"\s+")
_POSTED = re.compile(r"^(?:posted|date posted|job (?:id|requisition)|req(?:uisition)?\b|apply\b|view\b)", re.I)


@dataclass(frozen=True)
class AlertJob:
    tenant: str
    wd: str
    site: str
    path: str  # the posting's native id, as the list API gives it: `/job/<place>/<title>_<req>` or `/details/...`
    req_id: str
    title: str
    location: str

    @property
    def token(self) -> str:
        return f"{self.tenant}.{self.wd}/{self.site}"

    @property
    def url(self) -> str:
        return f"https://{self.tenant}.{self.wd}.myworkdayjobs.com/{self.site}{self.path}"

    @property
    def key(self) -> str:
        return f"{self.tenant}/{self.site}/{self.req_id}".lower()


@dataclass(frozen=True)
class ParsedAlert:
    result: Literal["parsed", "unparsed", "not_alert"]
    jobs: tuple[AlertJob, ...]
    sender: str
    subject: str


def _words(segment: str) -> str:
    text = urllib.parse.unquote(segment).replace("-", " ").replace("_", " ").replace("+", " ")
    return _SPACE.sub(" ", text).strip()


def _clean(text: str) -> str:
    return _SPACE.sub(" ", html.unescape(text or "")).strip()


def _unwrap(url: str, depth: int = 0) -> str:
    """The Workday link inside a wrapped one (Safe Links' `url=`, a tracker's redirect), else the link as it is."""
    if depth > 3:
        return url
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    host = (parts.hostname or "").lower()
    if host.endswith((".myworkdayjobs.com", ".myworkdaysite.com")):
        return url
    for values in urllib.parse.parse_qs(parts.query).values():
        for value in values:
            if value.lower().startswith(("http://", "https://")):
                inner = _unwrap(value, depth + 1)
                if (urllib.parse.urlsplit(inner).hostname or "").lower().endswith(
                        (".myworkdayjobs.com", ".myworkdaysite.com")):
                    return inner
    return url


def workday_link(url: str) -> tuple[str, str, str, str, str, str, str] | None:
    """`(tenant, wd, site, path, req_id, title, place)` for a Workday job link (wrapped or not), else None. The path
    is the posting's native id, the title and place are read from the address ('' when it has none)."""
    url = _unwrap(html.unescape(url.strip()))
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    segs = [s for s in parts.path.split("/") if s]
    if m := _TENANT_HOST.fullmatch(host):
        tenant, wd = m.group("tenant"), m.group("wd")
    elif m := _SITE_HOST.fullmatch(host):
        wd = m.group("wd")
        if segs and _LOCALE.fullmatch(segs[0]) and segs[0].lower() != "recruiting":
            segs = segs[1:]
        if len(segs) < 2 or segs[0].lower() != "recruiting":
            return None
        tenant, segs = segs[1].lower(), segs[2:]
    else:
        return None
    if segs and _LOCALE.fullmatch(segs[0]) and len(segs) > 1 and segs[1] not in ("job", "details"):
        segs = segs[1:]
    if len(segs) < 3 or segs[1] not in ("job", "details"):
        return None
    site, kind, rest = segs[0], segs[1], segs[2:]
    if kind == "details" and len(rest) != 1:
        return None
    path = "/" + "/".join([kind, *rest])
    if not _valid_path(path) or not re.fullmatch(r"[A-Za-z0-9_-]+", site):
        return None
    last = rest[-1]
    head, _, tail = last.rpartition("_")
    if head and re.search(r"\d", tail):
        req, title = tail, _words(head)
    else:
        req, title = last, _words(last)
    place = workday_place(rest[0]) if kind == "job" and len(rest) >= 2 else ""
    return tenant, wd, site, path, req, title, place


class _Links(HTMLParser):
    """Every `<a href>` with the text inside it."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._open: list[tuple[str, list[str]]] = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            href = dict(attrs).get("href") or ""
            self._open.append((href, []))

    def handle_data(self, data):
        for _, parts in self._open:
            parts.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self._open:
            href, parts = self._open.pop()
            self.links.append((href, _clean(" ".join(parts))))


def _parts(msg: Message) -> tuple[list[str], list[str]]:
    """The HTML parts and the plain text parts of the email, decoded."""
    htmls, texts = [], []
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        if ctype not in ("text/html", "text/plain"):
            continue
        try:
            body = part.get_content()
        except Exception:  # a broken charset or encoding: the raw payload, as text
            raw = part.get_payload(decode=True) or b""
            body = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        (htmls if ctype == "text/html" else texts).append(body if isinstance(body, str) else str(body))
    return htmls, texts


def _title_of(text: str) -> str:
    """A link text that reads as a job title, else ''."""
    t = _clean(text)
    if not t or len(t) > 200 or _NOT_TITLES.fullmatch(t) or _URL.fullmatch(t):
        return ""
    return t


def _place_under(title: str, texts: list[str]) -> str:
    """The line under the job's title in the plain text part, when it reads as a place."""
    if not title:
        return ""
    for text in texts:
        lines = [_clean(line) for line in text.splitlines()]
        lines = [line for line in lines if line]
        for i, line in enumerate(lines[:-1]):
            if line.casefold() == title.casefold() or line.casefold().startswith(title.casefold() + " "):
                nxt = lines[i + 1]
                if len(nxt) <= 80 and not _URL.search(nxt) and not _POSTED.match(nxt) and not nxt.startswith("<"):
                    return nxt.strip(" -|")
    return ""


def is_workday_sender(sender: str) -> bool:
    domain = parseaddr(sender or "")[1].rpartition("@")[2].lower()
    return any(domain == d or domain.endswith("." + d) for d in WORKDAY_DOMAINS)


def is_receipt(subject: str) -> bool:
    """A subject that reads as an application receipt and not as an alert."""
    return bool(_RECEIPT_WORDS.search(subject or "")) and not _ALERT_WORDS.search(subject or "")


def looks_like_alert(subject: str, text: str = "") -> bool:
    if is_receipt(subject):
        return False
    return bool(_ALERT_WORDS.search(subject or "") or _ALERT_WORDS.search(text[:4000] if text else ""))


def parse_alert(source: str, *, sender: str = "", subject: str = "") -> ParsedAlert:
    """The jobs one email names. `source` is the raw email (headers and body); `sender` and `subject` are what the
    mailbox listed, used when the source has none."""
    msg = message_from_string(source or "", policy=policy.default)
    sender = sender or str(msg.get("From", "") or "")
    subject = subject or str(msg.get("Subject", "") or "")
    htmls, texts = _parts(msg)
    if not htmls and not texts and not msg.is_multipart():
        texts = [msg.get_payload() if isinstance(msg.get_payload(), str) else ""]
    found: list[tuple[str, str]] = []
    for body in htmls:
        links = _Links()
        try:
            links.feed(body)
            links.close()
        except Exception:
            pass
        found += links.links
        found += [(u, "") for u in _URL.findall(body)]
    for body in texts:
        found += [(u, "") for u in _URL.findall(body)]
    jobs: dict[str, AlertJob] = {}
    titles: dict[str, str] = {}
    for href, text in found:
        got = workday_link(href)
        if got is None:
            continue
        tenant, wd, site, path, req, url_title, place = got
        title = _title_of(text)
        job = AlertJob(tenant=tenant, wd=wd, site=site, path=path, req_id=req, title=title or url_title,
                       location=place)
        if job.key not in jobs:
            jobs[job.key] = job
        elif title and not titles.get(job.key):
            jobs[job.key] = AlertJob(**{**jobs[job.key].__dict__, "title": title})
        if title:
            titles[job.key] = title
    plain = "\n".join(texts) or "\n".join(re.sub(r"<[^>]+>", "\n", h) for h in htmls)
    out = []
    for job in jobs.values():
        under = _place_under(job.title, [plain])
        if under:  # the alert's own words ("Santa Clara, CA") beat the address's ("Santa Clara CA")
            job = AlertJob(**{**job.__dict__, "location": under})
        if job.title:
            out.append(job)
    workday = is_workday_sender(sender)
    alert = looks_like_alert(subject, plain)
    if out and (alert or (workday and not is_receipt(subject))):
        return ParsedAlert("parsed", tuple(out), sender, subject)
    if workday and alert:
        return ParsedAlert("unparsed", (), sender, subject)
    return ParsedAlert("not_alert", (), sender, subject)
