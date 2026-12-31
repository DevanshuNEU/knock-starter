"""Interviewing (#349): the questions the Jobs page asks and his answers."""
from typing import Literal

from pydantic import Field

from outreach.api.models.base import Wire, WireRequest

FOLDER_MAX = 200
ROUND_MAX = 80


class InterviewChoice(Wire):
    company_id: int
    name: str
    detail: str  # "2 people, emailing": tells two records with one name apart


class InterviewQuestion(Wire):
    folder: str  # what an answer names
    step: Literal["interviewing", "which", "details"]  # yes or no; which company; round and next date
    text: str  # "Interviewing at Corvia?", "Interviewing at Sunbury? Which one?", "Interviewing at Corvia"
    choices: list[InterviewChoice]


class InterviewQuestionsView(Wire):
    questions: list[InterviewQuestion]


class InterviewAnswerBody(WireRequest):
    folder: str = Field(min_length=1, max_length=FOLDER_MAX)
    company_id: int | None = Field(ge=1)  # his yes for this company; null is his no (or None of these)


class InterviewAnswered(Wire):
    closed: list[str]  # the company his yes closed as Interviewing; empty for a no


class InterviewDetailsBody(WireRequest):
    folder: str = Field(min_length=1, max_length=FOLDER_MAX)
    round: str = Field(default="", max_length=ROUND_MAX)
    next_on: str | None = Field(default=None, max_length=10)  # YYYY-MM-DD, or null
    skip: bool = False


class CallRowWire(Wire):
    """A call Knock read from his mail (migration 0030)."""
    call_id: int
    company_id: int
    company_name: str
    call_at: str | None  # the call's moment (UTC) when the mail states it
    call_on: str | None  # its New York date
    when: str  # "Mon Dec 28 11:30am" (New York), or "no date in the mail"
    minutes: int | None
    channel: str
    channel_label: str
    stage: str
    stage_label: str
    signal: str
    signal_label: str  # "a booked call", "his reply picking a time", ...
    revision: int


class CallChangeWire(Wire):
    """A call Knock holds that the mail says is cancelled or moved (migration 0032), waiting for his click."""
    change_id: int
    company_id: int
    company_name: str
    kind: Literal["cancel", "move"]
    old_on: str  # the New York date Knock holds now
    old_when: str  # "Tue Dec 22"
    new_at: str | None  # a move's new moment (UTC) when the mail states it
    new_on: str | None
    new_when: str | None  # "Wed Dec 23 2pm" (New York), or null
    signal: str
    signal_label: str  # "Their reply", "Calendar notice", ...
    revision: int


class CallsView(Wire):
    new: list[CallRowWire]  # waiting for his Keep or Not a call, soonest first
    ahead: list[CallRowWire]  # kept calls from today on, soonest first
    changes: list[CallChangeWire]  # cancels and moves waiting for his Keep or Not right, soonest call first


class CallDecisionBody(WireRequest):
    action: Literal["keep", "dismiss"]
    revision: int = Field(ge=1)
