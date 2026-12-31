"""robots.txt, read as RFC 9309 says, for the once-a-day readers (#7B).

`parse_robots(text, agent)` keeps the rules of the groups that name the crawler's product token, else the `*` groups,
and every `Sitemap:` line. `allows(path)` is the longest match: a pattern may hold `*` (any run of characters) and end
in `$` (the end of the path); an Allow wins a tie, and no rule at all allows. `from_answer` turns the answer to a
robots.txt request into rules: 200 is the file, 401, 404 and 410 (and any other 4xx but 403 and 429) allow everything,
as the RFC says. A 403, a 429, a 5xx and no answer at all are not an answer a reader may go on with: the caller stops
the host for the day instead (client.py), so this module never sees them.
"""
from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass

__all__ = ["Robots", "ALLOW_ALL", "parse_robots", "from_answer", "PRODUCT_TOKEN"]

# The product token of the declared User-Agent ("outreach-crawler/1.0 (personal job search)").
PRODUCT_TOKEN = "outreach-crawler"
_LINE = re.compile(r"^\s*([A-Za-z-]+)\s*:\s*(.*?)\s*$")


@dataclass(frozen=True)
class Robots:
    """The rules for this crawler: `(allow, pattern)` pairs, and the sitemaps the file names, in file order."""
    rules: tuple[tuple[bool, str], ...] = ()
    sitemaps: tuple[str, ...] = ()

    def allows(self, url_or_path: str) -> bool:
        """True when the path (with its query) may be fetched: the longest matching pattern decides, Allow on a tie."""
        parts = urllib.parse.urlsplit(url_or_path)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        best_len, best_allow = -1, True
        for allow, pattern in self.rules:
            if _matches(pattern, path) and (len(pattern) > best_len or (len(pattern) == best_len and allow)):
                best_len, best_allow = len(pattern), allow
        return best_allow


ALLOW_ALL = Robots()


def _matches(pattern: str, path: str) -> bool:
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = ".*".join(re.escape(_norm(piece)) for piece in body.split("*"))
    return re.match(regex + ("$" if anchored else ""), _norm(path)) is not None


def _norm(text: str) -> str:
    """Percent escapes in one spelling (upper case), so `%2f` and `%2F` compare equal."""
    return re.sub(r"%[0-9a-fA-F]{2}", lambda m: m.group(0).upper(), text)


def parse_robots(text: str, agent: str = PRODUCT_TOKEN) -> Robots:
    """The rules of the groups for `agent` (case blind), else of the `*` groups; a file with neither allows everything.
    A group is one or more `User-agent` lines and the rules after them. `Sitemap` lines count wherever they stand."""
    agent = agent.lower()
    groups: list[tuple[set[str], list[tuple[bool, str]]]] = []
    sitemaps: list[str] = []
    agents: set[str] = set()
    rules: list[tuple[bool, str]] = []
    in_rules = False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0]
        m = _LINE.match(line)
        if not m:
            continue
        key, value = m.group(1).lower(), m.group(2)
        if key == "sitemap":
            if value:
                sitemaps.append(value)
            continue
        if key == "user-agent":
            if in_rules:  # a User-agent after rules starts a new group
                groups.append((agents, rules))
                agents, rules, in_rules = set(), [], False
            agents.add(value.lower())
            continue
        if key in ("allow", "disallow") and agents:
            in_rules = True
            if value:  # an empty Disallow allows everything: no rule
                rules.append((key == "allow", value if value.startswith(("/", "*")) else "/" + value))
    if agents:
        groups.append((agents, rules))
    mine = [r for names, rs in groups if any(n != "*" and n in agent for n in names) for r in rs]
    if not any(any(n != "*" and n in agent for n in names) for names, _ in groups):
        mine = [r for names, rs in groups if "*" in names for r in rs]
    return Robots(tuple(mine), tuple(dict.fromkeys(sitemaps)))


def from_answer(status: int, body: str) -> Robots:
    """The rules a robots.txt answer gives: the file's on a 200, everything allowed on a 4xx (RFC 9309 2.3.1.3).
    The caller never passes a 403, a 429 or a 5xx: those stop the host instead."""
    if status == 200:
        return parse_robots(body)
    if 400 <= status < 500:
        return ALLOW_ALL
    raise ValueError(f"a robots.txt answer of HTTP {status} gives no rules")
