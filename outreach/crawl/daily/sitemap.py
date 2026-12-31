"""Sitemap files (sitemaps.org 0.9): a `<urlset>` of pages or a `<sitemapindex>` of more sitemap files (#7B).

Read with plain patterns, never an XML parser that expands entities: a sitemap is a flat list of `<loc>` and
`<lastmod>`, and a hostile file must not be able to grow in memory. A gzip body is unpacked first, within the same
size cap the client used. Some SuccessFactors sites answer their sitemap address with a Google jobs feed instead (RSS, one `<item>` a
job; Skyworks, 2026-12-26): its item links are the pages. Anything else raises ValueError, so an HTML page or a
challenge page is never read as an empty sitemap.
"""
from __future__ import annotations

import gzip
import html
import re
import zlib
from dataclasses import dataclass

__all__ = ["Entry", "Sitemap", "parse_sitemap", "MAX_UNPACKED"]

MAX_UNPACKED = 50_000_000  # bytes a gzip sitemap may unpack to (the protocol caps a file at 50 MB unpacked)
_URLSET = re.compile(r"<(?:[A-Za-z0-9_]+:)?urlset\b", re.I)
_INDEX = re.compile(r"<(?:[A-Za-z0-9_]+:)?sitemapindex\b", re.I)
_BLOCK = {False: re.compile(r"<(?:[A-Za-z0-9_]+:)?url\b[^>]*>(.*?)</(?:[A-Za-z0-9_]+:)?url\s*>", re.S | re.I),
          True: re.compile(r"<(?:[A-Za-z0-9_]+:)?sitemap\b[^>]*>(.*?)</(?:[A-Za-z0-9_]+:)?sitemap\s*>", re.S | re.I)}
_FEED = re.compile(r"<rss\b[^>]*\bxmlns:g=", re.I)
_CDATA = re.compile(r"<!\[CDATA\[.*?\]\]>", re.S)
_ITEM = re.compile(r"<item\b[^>]*>(.*?)</item\s*>", re.S | re.I)
_LINK = re.compile(r"<link\s*>\s*(.*?)\s*</link\s*>", re.S | re.I)
_LOC = re.compile(r"<(?:[A-Za-z0-9_]+:)?loc\s*>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</(?:[A-Za-z0-9_]+:)?loc\s*>",
                  re.S | re.I)
_LASTMOD = re.compile(r"<(?:[A-Za-z0-9_]+:)?lastmod\s*>\s*(.*?)\s*</(?:[A-Za-z0-9_]+:)?lastmod\s*>", re.S | re.I)


@dataclass(frozen=True)
class Entry:
    loc: str
    lastmod: str | None = None


@dataclass(frozen=True)
class Sitemap:
    """`index` is True for a sitemap index, whose entries are more sitemap files; else they are pages."""
    index: bool
    entries: tuple[Entry, ...]


def _unpack(body: bytes) -> bytes:
    if body[:2] != b"\x1f\x8b":
        return body
    try:
        out = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(body, MAX_UNPACKED + 1)
    except (zlib.error, gzip.BadGzipFile) as e:
        raise ValueError(f"the gzip sitemap does not unpack ({e})") from e
    if len(out) > MAX_UNPACKED:
        raise ValueError(f"the gzip sitemap unpacks to over {MAX_UNPACKED} bytes")
    return out


def parse_sitemap(body: bytes) -> Sitemap:
    text = _unpack(body).decode("utf-8", errors="replace")
    head = text[:4096]
    if _FEED.search(head):
        links = (_LINK.search(_CDATA.sub("", item.group(1))) for item in _ITEM.finditer(text))
        urls = (html.unescape(m.group(1)) for m in links if m)
        return Sitemap(False, tuple(Entry(u) for u in urls if u.lower().startswith(("http://", "https://"))))
    index = bool(_INDEX.search(head))
    if not index and not _URLSET.search(head):
        raise ValueError("the answer is not a sitemap (no urlset or sitemapindex)")
    entries: list[Entry] = []
    for block in _BLOCK[index].finditer(text):
        loc = _LOC.search(block.group(1))
        if not loc:
            continue
        url = html.unescape(loc.group(1).strip())
        if not url.lower().startswith(("http://", "https://")):
            continue
        mod = _LASTMOD.search(block.group(1))
        entries.append(Entry(url, html.unescape(mod.group(1)).strip() if mod else None))
    return Sitemap(index, tuple(entries))
