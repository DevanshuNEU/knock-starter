"""One job page as a search engine reads it: the schema.org JobPosting the page publishes (#7B).

Phenom, Radancy, Workday and most company sites put a JSON-LD `JobPosting` in the page; SuccessFactors marks the same
fields up as microdata (`itemprop`). Jobvite publishes neither, so its page is read by its own classes. Every field is
optional except the title: a page with no title is not a job page (`None`).
"""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser

from outreach.crawl.ats._common import d10, utc_time
from outreach.crawl.text import html_to_text

__all__ = ["JobPage", "parse_job_page", "page_text"]

_LD = re.compile(r"<script[^>]*type\s*=\s*[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.S | re.I)
_SPACES = re.compile(r"\s+")
# "Tue Dec 15 00:00:00 UTC 2026", the date SuccessFactors gives.
_JAVA_DATE = re.compile(r"[A-Z][a-z]{2} ([A-Z][a-z]{2}) (\d{1,2}) [\d:]{8} [A-Z]{2,5} (\d{4})")


@dataclass(frozen=True)
class JobPage:
    title: str
    location: str = ""
    country: str | None = None
    posted_on: str | None = None
    posted_at: str | None = None
    text: str = ""


def _plain(value) -> str:
    return _SPACES.sub(" ", html.unescape(value)).strip() if isinstance(value, str) else ""


def _date(value) -> tuple[str | None, str | None]:
    """`(posted_on, posted_at)` from a page's date: a time when it gives one, else only the day."""
    if not isinstance(value, str) or not value.strip():
        return None, None
    value = value.strip()
    m = _JAVA_DATE.fullmatch(value)
    if m:
        try:
            day = datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%b %d %Y")
        except ValueError:
            return None, None
        return day.replace(tzinfo=timezone.utc).strftime("%Y-%m-%d"), None
    on = d10(value)
    at = utc_time(value) if on and len(value) > 10 else None
    return on, at


def _country(value) -> str:
    if isinstance(value, dict):
        value = value.get("name") or value.get("addressCountry") or ""
    return _plain(value)


def _places(location) -> tuple[list[str], set[str]]:
    """Each place as "Locality, Region, Country" and the countries named."""
    items = location if isinstance(location, list) else [location]
    places: list[str] = []
    countries: set[str] = set()
    for item in items:
        address = item.get("address") if isinstance(item, dict) else None
        if isinstance(address, list):
            address = address[0] if address else None
        if not isinstance(address, dict):
            continue
        country = _country(address.get("addressCountry"))
        parts = [_plain(address.get(k)) for k in ("addressLocality", "addressRegion")] + [country]
        place = ", ".join(dict.fromkeys(p for p in parts if p))
        if place:
            places.append(place)
        if country:
            countries.add(country)
    return places, countries


def _postings(node):
    """Every JobPosting object in a JSON-LD value, through lists and `@graph`."""
    if isinstance(node, list):
        for item in node:
            yield from _postings(item)
    elif isinstance(node, dict):
        kind = node.get("@type")
        if kind == "JobPosting" or (isinstance(kind, list) and "JobPosting" in kind):
            yield node
        if "@graph" in node:
            yield from _postings(node["@graph"])


def _from_json_ld(page: str) -> JobPage | None:
    for block in _LD.finditer(page):
        try:
            data = json.loads(block.group(1).strip(), strict=False)
        except ValueError:
            continue
        for posting in _postings(data):
            title = _plain(posting.get("title"))
            if not title:
                continue
            places, countries = _places(posting.get("jobLocation"))
            if not places and posting.get("jobLocationType") == "TELECOMMUTE":
                need = posting.get("applicantLocationRequirements")
                names = [_country(n.get("name") if isinstance(n, dict) else n)
                         for n in (need if isinstance(need, list) else [need])]
                places = [f"Remote, {n}" for n in names if n] or ["Remote"]
            on, at = _date(posting.get("datePosted"))
            desc = posting.get("description")
            if isinstance(desc, str) and "&lt;" in desc and "<" not in desc:
                desc = html.unescape(desc)  # Phenom escapes the HTML of its description once more
            return JobPage(title=title, location="; ".join(dict.fromkeys(places)),
                           country=next(iter(countries)) if len(countries) == 1 else None,
                           posted_on=on, posted_at=at, text=html_to_text(desc) if isinstance(desc, str) else "")
    return None


class _Marked(HTMLParser):
    """Collects the text (and `content`) of elements with an `itemprop`, and the inner HTML of elements with one of
    `classes`, depth-tracked so a nested element of the same tag does not end the capture early."""

    _VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source",
                       "track", "wbr"})

    def __init__(self, classes: tuple[str, ...]):
        super().__init__(convert_charrefs=True)
        self.classes = classes
        self.props: dict[str, str] = {}
        self.blocks: dict[str, str] = {}
        self._open: list[tuple[str, str, int, list[str]]] = []  # (kind, name, depth, pieces)
        self._depth = 0

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        for kind, _, _, pieces in self._open:
            if kind == "class":
                pieces.append(self.get_starttag_text() or "")
        prop = a.get("itemprop", "")
        if prop and "content" in a and prop not in self.props:
            self.props[prop] = a["content"]
        if tag in self._VOID:
            return
        self._depth += 1
        if prop and prop not in self.props:
            self._open.append(("prop", prop, self._depth, []))
        for cls in a.get("class", "").split():
            if cls in self.classes and cls not in self.blocks:
                self._open.append(("class", cls, self._depth, []))

    def handle_endtag(self, tag):
        if tag in self._VOID:
            return
        for kind, name, depth, pieces in list(self._open):
            if depth == self._depth:
                self._open.remove((kind, name, depth, pieces))
                if kind == "prop":
                    self.props.setdefault(name, "".join(pieces))
                else:
                    self.blocks.setdefault(name, "".join(pieces))
            elif kind == "class":
                pieces.append(f"</{tag}>")
        self._depth = max(0, self._depth - 1)

    def handle_data(self, data):
        for _, _, _, pieces in self._open:
            pieces.append(html.escape(data, quote=False))


def _from_marks(page: str) -> JobPage | None:
    p = _Marked(("jv-job-detail-description", "jv-job-detail-meta", "jv-header"))
    p.feed(page)
    p.close()
    props, blocks = p.props, p.blocks
    title = _plain(html_to_text(props.get("title", ""))) or _plain(html_to_text(blocks.get("jv-header", "")))
    if not title:
        return None
    parts = [_plain(html_to_text(props.get(k, ""))) for k in ("streetAddress", "addressLocality", "addressRegion",
                                                               "addressCountry")]
    location = ", ".join(dict.fromkeys(x for x in parts if x))
    if not location and "jv-job-detail-meta" in blocks:
        # Jobvite: "Engineering | San Jose, California | Req.Num.: 123", separated by spans.
        meta = [_plain(x) for x in re.split(r"<span[^>]*jv-inline-separator[^>]*>\s*</span>",
                                            blocks["jv-job-detail-meta"])]
        meta = [_plain(html_to_text(x)) for x in meta]
        places = [x for x in meta if x and not x.lower().startswith("req")]
        location = places[1] if len(places) > 1 else ""
    on, at = _date(props.get("datePosted"))
    body = props.get("description") or blocks.get("jv-job-detail-description", "")
    return JobPage(title=title, location=location, country=_plain(props.get("addressCountry")) or None,
                   posted_on=on, posted_at=at, text=html_to_text(body) if body else "")


def parse_job_page(page: str) -> JobPage | None:
    """The page's job, or None when it publishes none (no JobPosting, no marked-up title)."""
    return _from_json_ld(page) or _from_marks(page)


def page_text(page: JobPage) -> str:
    """The posting text Knock stores: where the job is, then its description (the shape Workday's bodies have)."""
    head = [f"Locations: {page.location}"] if page.location else []
    return "\n".join(head + ([page.text] if page.text else []))
