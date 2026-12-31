"""Reads for the Posts page (#341)."""
import datetime
import sqlite3

from outreach.api.models.posts import PostPoll, PostRow, PostSearch, PostsView
from outreach.leads.rules import load_leads_config

WINDOW_DAYS = 30
OTHER_CAP = 100

_SELECT = (
    "SELECT p.*, c.author_handle AS copy_of_handle FROM lead_post p LEFT JOIN lead_post c ON c.id = p.copy_of ")
_ORDER = " ORDER BY coalesce(p.posted_at, p.first_seen_at) DESC, p.id DESC"


def _known(value: str | None) -> str | None:
    """None for DMtheFounder's placeholders: "unknown" as a role, "Unknown (stealth startup ...)" as a company. The
    stored value is kept; the page just shows nothing rather than the word."""
    if value is None or value.strip().lower() == "unknown" or value.strip().lower().startswith("unknown ("):
        return None
    return value


def _row(r: sqlite3.Row) -> PostRow:
    return PostRow(
        lead_id=r["id"], source=r["source"], url=r["url"], post_url=r["post_url"], title=r["title"], text=r["text"],
        author_handle=r["author_handle"], author_name=r["author_name"], author_role=_known(r["author_role"]),
        company_name=_known(r["company_name"]), company_website=r["company_website"], company_id=r["company_id"],
        location=r["location"], posted_at=r["posted_at"], first_seen=r["first_seen_at"], verdict=r["verdict"],
        why=r["why"], warning=r["warning"], status=r["status"], status_at=r["status_at"],
        copy_of_handle=r["copy_of_handle"])


def _since(now: str) -> str:
    at = datetime.datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ") - datetime.timedelta(days=WINDOW_DAYS)
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def post_row(conn: sqlite3.Connection, lead_id: int) -> PostRow | None:
    r = conn.execute(_SELECT + "WHERE p.id = ?", (lead_id,)).fetchone()
    return _row(r) if r else None


def posts_view(conn: sqlite3.Connection, now: str) -> PostsView:
    since = _since(now)
    fit = [_row(r) for r in conn.execute(_SELECT + "WHERE p.verdict = 'fit' AND p.first_seen_at >= ?" + _ORDER, (since,))]
    other_count = conn.execute("SELECT count(*) FROM lead_post WHERE verdict = 'other' AND first_seen_at >= ?",
                               (since,)).fetchone()[0]
    other = [_row(r) for r in conn.execute(
        _SELECT + "WHERE p.verdict = 'other' AND p.first_seen_at >= ?" + _ORDER + " LIMIT ?", (since, OTHER_CAP))]
    poll = conn.execute("SELECT at, ok, line FROM lead_poll WHERE source = 'dmtf'").fetchone()
    return PostsView(
        as_of=now, fit=fit, other=other, other_count=other_count,
        searches=[PostSearch(label=label, url=url) for label, url in load_leads_config().searches],
        poll=PostPoll(at=poll["at"], ok=bool(poll["ok"]), line=poll["line"]) if poll else None)
