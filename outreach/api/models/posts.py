"""The Posts page (#341): founders' hiring posts, his paste of an X link, and his mark on a post."""
from typing import Annotated, Literal

from pydantic import Field

from outreach.api.models.base import Wire, WireRequest

PostSource = Literal["dmtf", "x_clip"]
PostVerdict = Literal["fit", "other"]
PostStatus = Literal["new", "dm_sent", "emailed", "skipped"]


class PostRow(Wire):
    lead_id: int
    source: PostSource
    url: str  # the DMtheFounder role page, or the X post
    post_url: str | None  # the X post when known
    title: str
    text: str
    author_handle: str | None
    author_name: str | None
    author_role: str | None
    company_name: str | None
    company_website: str | None
    company_id: int | None  # a company Knock already knows by its domain
    location: str | None
    posted_at: str | None
    first_seen: str
    verdict: PostVerdict
    why: str
    warning: str
    status: PostStatus
    status_at: str | None
    copy_of_handle: str | None


class PostSearch(Wire):
    label: str
    url: str


class PostPoll(Wire):
    at: str
    ok: bool
    line: str


class PostsView(Wire):
    as_of: str
    fit: list[PostRow]
    other: list[PostRow]
    other_count: int
    searches: list[PostSearch]
    poll: PostPoll | None  # DMtheFounder's last read; None before the first


class ClipBody(WireRequest):
    url: Annotated[str, Field(min_length=1, max_length=2000)]


class MarkBody(WireRequest):
    status: PostStatus
