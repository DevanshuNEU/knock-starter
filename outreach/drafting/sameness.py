"""Sameness across his first emails (#203): what he has used lately, and what a draft repeats.

The tell people actually catch is the same lines across many emails, not any one email (lab, 2026-11-09). This module
reads his first emails as one corpus and answers the questions the checks and the brief ask. It only reads; it makes
no model calls.

A sentence counts when it has at least `MIN_WORDS` words, after the greeting line and above the sign-off and the
signature. Text is compared lowercased, with punctuation dropped and spaces collapsed.

The pre-claim check scans the whole corpus before every send, so each body is split once per signature and kept
(`_parsed`), and a scan reads the signature file once, not once per body. Same text and signature in, same sentences
out: the cache changes the speed only.
"""
from __future__ import annotations

import re
import sqlite3
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache

from outreach.drafting.signature import signature_lines

__all__ = ["FIRST_EMAIL_STATES", "Corpus", "Index", "core", "load_corpus", "load_index", "sentences",
           "first_sentence", "overused", "recent_openings", "recent_subjects", "evidence_used", "lead_sentences"]

# A first email that is a real draft or a real email (the checks' OPEN_STATES): planned rows are empty, skipped ones
# never go out.
FIRST_EMAIL_STATES = ("drafted", "approved", "sending", "send_unknown", "sent", "failed")
MIN_WORDS = 6
RUN = 6  # the length of a run of words the brief reports as overused
GREETING = re.compile(r"^\s*(hi|hello|hey|dear)\b[^\n]{0,40},\s*$", re.I)
URL = re.compile(r"https?://\S+?(?=[.,;:!?)\]]*(?:\s|$))", re.I)  # a full stop after a link still ends the sentence
ENDS = re.compile(r"(?<=[.!?])\s+|\n+")


@dataclass(frozen=True)
class Corpus:
    bodies: tuple[str, ...]  # newest first
    subjects: tuple[str, ...]


def core(body: str, want: list[str] | tuple[str, ...] | None = None) -> str:
    """The body without its greeting line, and without the signature (`want`, else the file's) and the sign-off word
    line before it."""
    text = body.replace("’", "'").rstrip()
    want = signature_lines() if want is None else list(want)
    lines = [(m.start(), m.group().strip()) for m in re.finditer(r"[^\n]+", text) if m.group().strip()]
    if len(lines) >= len(want) and [t for _, t in lines[-len(want):]] == want:
        text = text[:lines[-len(want)][0]].rstrip()
        head, _, last = text.rpartition("\n")
        if head and len(last.split()) <= 3 and last.strip().endswith(","):
            text = head.rstrip()
    first, _, rest = text.partition("\n")
    if GREETING.match(first):
        text = rest
    return text.strip()


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s']", " ", text.lower()).replace(" '", " ").replace("' ", " ").split()).strip("'")


@lru_cache(maxsize=8192)
def _parsed(body: str, want: tuple[str, ...]) -> tuple[str, ...]:
    parts = (_norm(p) for p in ENDS.split(URL.sub(" ", core(body, want))))
    return tuple(p for p in parts if p)


def _signature() -> tuple[str, ...]:
    return tuple(signature_lines())


def _all_sentences(body: str, want: tuple[str, ...] | None = None) -> list[str]:
    return list(_parsed(body, _signature() if want is None else want))


def sentences(body: str, want: tuple[str, ...] | None = None) -> list[str]:
    return [s for s in _all_sentences(body, want) if len(s.split()) >= MIN_WORDS]


def lead_sentences(body: str, n: int = 2) -> list[str]:
    """The first `n` sentences of the body (greeting, links and signature left out), compared text as above."""
    return _all_sentences(body)[:n]


def first_sentence(body: str) -> str:
    found = _all_sentences(body)
    return found[0] if found else ""


def load_corpus(conn: sqlite3.Connection, *, exclude_message_id: int | None) -> Corpus:
    rows = conn.execute(
        f"SELECT body, subject FROM message WHERE seq = 0 AND state IN ({','.join('?' * len(FIRST_EMAIL_STATES))}) "
        "AND message_id IS NOT ? ORDER BY created_at DESC, message_id DESC",
        (*FIRST_EMAIL_STATES, exclude_message_id)).fetchall()
    return Corpus(bodies=tuple(r[0] for r in rows), subjects=tuple(r[1] for r in rows))


def _opening(body: str, words: int, want: tuple[str, ...] | None = None) -> str:
    found = _all_sentences(body, want)
    return " ".join((found[0] if found else "").split()[:words])


class Index:
    """Every first email's sentences, counted once for many drafts: how many emails hold each one, and how each email
    opens. `rows` are `(message_id, body)`, newest first; `exclude` leaves one email (the draft itself) out."""

    def __init__(self, rows: Iterable[tuple[int, str]]):
        self._want = _signature()
        self._bodies: dict[int, str] = {}
        self._order: list[int] = []
        self._counts: Counter = Counter()
        for message_id, body in rows:
            self._bodies[message_id] = body
            self._order.append(message_id)
            self._counts.update(set(sentences(body, self._want)))

    def reused(self, body: str, *, exclude: int | None, min_count: int = 3) -> list[tuple[str, int]]:
        """Each sentence of `body` found in at least `min_count` other emails, with its count, most first."""
        mine = list(dict.fromkeys(sentences(body, self._want)))
        own = self._bodies.get(exclude) if exclude is not None else None
        left_out = set(sentences(own, self._want)) if own is not None else set()
        counts = {s: self._counts[s] - (s in left_out) for s in mine}
        return sorted(((s, n) for s, n in counts.items() if n >= min_count), key=lambda x: (-x[1], mine.index(x[0])))

    def opening_count(self, body: str, *, exclude: int | None, last: int = 100, words: int = 4) -> int:
        """How many of the newest `last` other emails open with the same first `words` words as `body`."""
        key = _opening(body, words, self._want)
        if not key:
            return 0
        newest = [m for m in self._order[:last + 1] if m != exclude][:last]
        return sum(1 for m in newest if _opening(self._bodies[m], words, self._want) == key)


def load_index(conn: sqlite3.Connection) -> Index:
    return Index(tuple(r) for r in conn.execute(
        f"SELECT message_id, body FROM message WHERE seq = 0 AND state IN ({','.join('?' * len(FIRST_EMAIL_STATES))}) "
        "ORDER BY created_at DESC, message_id DESC", FIRST_EMAIL_STATES))


def overused(corpus: Corpus, min_count: int = 10, limit: int = 30) -> list[dict]:
    """Sentences and runs of `RUN` words found in at least `min_count` emails, most first."""
    counts = Counter()
    for body in corpus.bodies:
        found = set(sentences(body))
        for s in _all_sentences(body):
            w = s.split()
            found.update(" ".join(w[i:i + RUN]) for i in range(len(w) - RUN + 1))
        counts.update(found)
    hits = [(t, n) for t, n in counts.items() if n >= min_count]
    hits.sort(key=lambda x: (-x[1], x[0]))
    return [{"text": t, "count": n} for t, n in hits[:limit]]


def recent_openings(corpus: Corpus, n: int = 30) -> list[str]:
    return [s for s in (first_sentence(b) for b in corpus.bodies[:n]) if s]


def recent_subjects(corpus: Corpus, n: int = 30) -> list[str]:
    return list(corpus.subjects[:n])


def evidence_used(conn: sqlite3.Connection, *, since: str) -> dict[str, int]:
    """How many first emails created at or after `since` leaned on each project (the `project` field)."""
    rows = conn.execute(
        f"SELECT project, COUNT(*) FROM message WHERE seq = 0 AND state IN ({','.join('?' * len(FIRST_EMAIL_STATES))}) "
        "AND project <> '' AND created_at >= ? GROUP BY project ORDER BY COUNT(*) DESC, project",
        (*FIRST_EMAIL_STATES, since)).fetchall()
    return {r[0]: r[1] for r in rows}
