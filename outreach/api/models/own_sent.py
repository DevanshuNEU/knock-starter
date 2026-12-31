"""Sent outside Knock (#354): the one grouped question the Jobs page asks about people he emailed by hand."""
from typing import Annotated

from pydantic import Field

from outreach.api.models.base import Wire, WireRequest

KEY_MAX = 300


class OwnSentGroup(Wire):
    key: str             # what an answer names
    name: str            # the company, or the domain when Knock has no company for it
    detail: str          # "2 people, last emailed Dec 2"
    addresses: list[str]
    can_add: bool        # false: no company to add them to (free mail, a school), so only Dismiss


class OwnSentView(Wire):
    text: str                   # the question, one sentence; empty when nothing waits
    groups: list[OwnSentGroup]  # newest email first
    other: list[OwnSentGroup]   # probably not job contacts: folded away, still his to answer


class OwnSentAnswerBody(WireRequest):
    keys: list[Annotated[str, Field(min_length=1, max_length=KEY_MAX)]] = Field(min_length=1, max_length=500)
    add: bool  # true: Add (Knock knows them and never cold-emails them); false: Dismiss (never asked again)


class OwnSentAnswered(Wire):
    added: list[str]  # the groups added, by name
    dismissed: int    # how many groups were dismissed
