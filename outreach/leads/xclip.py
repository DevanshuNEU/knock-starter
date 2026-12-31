"""An X post the owner pastes (#341, #9 founder posts ruling 2026-11-30).

He finds the post himself, on X, and pastes its link. Knock reads that one post through X's public oEmbed endpoint
(`publish.x.com/oembed`, the documented way to embed a post; free, no key) and nothing else: it never loads an x.com
page, never searches X and never signs in. The text, the author's name and the date come from the embed HTML; the
handle comes from the embed's `author_url`, so a link pasted with the wrong handle still names the real author.

A pasted post is always shown (`fit`, "You picked it."); a rule it fails becomes its warning. Every refusal is a
`ClipRefused` whose `message` is the line the Posts page shows him.
"""
from __future__ import annotations

import datetime
import html
import re
import sqlite3
import urllib.parse
from html.parser import HTMLParser

import live_checkout
from outreach.leads.rules import clip_warning, load_leads_config
from outreach.leads.store import LeadIn, insert_lead
from outreach.net import HttpClient, UrllibClient

__all__ = ["ClipRefused", "clip", "make_client", "normalize_post_url", "oembed_request_url", "parse_oembed",
           "read_clip", "seen_clip", "store_clip"]

_HOSTS = {"x.com", "www.x.com", "mobile.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com"}
_POST_PATH = re.compile(r"^/(\w{1,15})/status(?:es)?/(\d{1,25})(?:/.*)?$")
_TITLE_CAP = 120
NOT_A_POST = "Paste a link to one post on X."
GONE = "X would not show that post. It may be deleted or private."
UNREACHABLE = "Could not reach X. Try again in a minute."
NOT_LIVE = "Adding X posts works only in the live Knock."


class ClipRefused(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def make_client() -> HttpClient | None:
    """The real client in the live checkout, else None (tests and workspaces never reach X)."""
    return UrllibClient() if live_checkout.is_live() else None


def normalize_post_url(url: str) -> tuple[str, str, str]:
    """(`https://x.com/<handle>/status/<id>`, handle, id) for a link to one post; ClipRefused for anything else."""
    raw = (url or "").strip()
    if raw and "://" not in raw:
        raw = "https://" + raw
    parts = urllib.parse.urlsplit(raw)
    match = _POST_PATH.match(parts.path) if parts.scheme in ("http", "https") else None
    if (parts.hostname or "").lower() not in _HOSTS or match is None:
        raise ClipRefused(NOT_A_POST)
    handle, status_id = match.groups()
    return f"https://x.com/{handle}/status/{status_id}", handle, status_id


def oembed_request_url(endpoint: str, canonical: str) -> str:
    return f"{endpoint}?{urllib.parse.urlencode({'url': canonical, 'omit_script': 'true', 'dnt': 'true'})}"


class _Embed(HTMLParser):
    """The post text (the blockquote's `<p>`, `<br>` as a new line) and the date link's text."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text: list[str] = []
        self.links: list[str] = []
        self._in_p = False
        self._after_p = False
        self._link: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "p" and not self._after_p:
            self._in_p = True
        elif tag == "br" and self._in_p:
            self.text.append("\n")
        elif tag == "a" and self._after_p:
            self._link = []

    def handle_endtag(self, tag):
        if tag == "p" and self._in_p:
            self._in_p, self._after_p = False, True
        elif tag == "a" and self._link is not None:
            self.links.append("".join(self._link).strip())
            self._link = None

    def handle_data(self, data):
        if self._in_p:
            self.text.append(data)
        elif self._link is not None:
            self._link.append(data)


def _date(text: str | None) -> str | None:
    try:
        return datetime.datetime.strptime(text or "", "%B %d, %Y").strftime("%Y-%m-%dT00:00:00Z")
    except ValueError:
        return None


def parse_oembed(body: object) -> tuple[str, str | None, str | None]:
    """(post text, author name, posted_at) from an oEmbed answer."""
    if not isinstance(body, dict) or not isinstance(body.get("html"), str):
        raise ClipRefused(UNREACHABLE)
    embed = _Embed()
    embed.feed(body["html"])
    text = "\n".join(line.strip() for line in html.unescape("".join(embed.text)).split("\n")).strip()
    name = body.get("author_name") if isinstance(body.get("author_name"), str) else None
    return text, (name or None), _date(embed.links[-1] if embed.links else None)


def _handle_from(body: dict, fallback: str) -> str:
    match = re.match(r"^https://(?:x|twitter)\.com/(\w{1,15})/?$", str(body.get("author_url", "")))
    return match.group(1) if match else fallback


def seen_clip(conn: sqlite3.Connection, status_id: str) -> int | None:
    row = conn.execute("SELECT id FROM lead_post WHERE source = 'x_clip' AND source_key = ?", (status_id,)).fetchone()
    return row[0] if row else None


def read_clip(client: HttpClient | None, canonical: str, handle: str, status_id: str) -> tuple[LeadIn, str]:
    """Read one post through oEmbed: the row to store and its warning. No store access, so a caller can read X
    before it takes the store's write lock."""
    if client is None:
        raise ClipRefused(NOT_LIVE)
    try:
        reply = client.get(oembed_request_url(load_leads_config().oembed_url, canonical),
                           {"accept": "application/json"}, follow_redirects=True)
    except Exception as err:
        raise ClipRefused(UNREACHABLE) from err
    if reply.status in (403, 404):
        raise ClipRefused(GONE)
    if reply.status != 200:
        raise ClipRefused(UNREACHABLE)
    try:
        body = reply.json()
    except ValueError as err:
        raise ClipRefused(UNREACHABLE) from err
    text, name, posted_at = parse_oembed(body)
    if not text:
        raise ClipRefused(GONE)
    first_line = next((line for line in text.split("\n") if line.strip()), text)
    lead = LeadIn(source="x_clip", source_key=status_id, url=canonical, post_url=canonical,
                  title=first_line[:_TITLE_CAP], text=text, author_handle=_handle_from(body, handle), author_name=name,
                  posted_at=posted_at)
    return lead, clip_warning(text)


def store_clip(conn: sqlite3.Connection, lead: LeadIn, warning: str, now: str) -> int:
    """Store a read post; a post stored meanwhile returns its row."""
    lead_id = insert_lead(conn, lead, verdict="fit", why="You picked it.", warning=warning, now=now)
    return lead_id if lead_id is not None else seen_clip(conn, lead.source_key)


def clip(conn: sqlite3.Connection, client: HttpClient | None, url: str, now: str) -> int:
    """Store the pasted post and return its id; a post pasted before returns its first row without reading X."""
    canonical, handle, status_id = normalize_post_url(url)
    seen = seen_clip(conn, status_id)
    if seen is not None:
        return seen
    lead, warning = read_clip(client, canonical, handle, status_id)
    return store_clip(conn, lead, warning, now)
