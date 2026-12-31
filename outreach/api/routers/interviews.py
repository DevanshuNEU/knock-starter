"""Interviewing (#349): `GET /api/interviews` lists the questions the Jobs page asks, one per company with a mock
interview folder in the vault; `POST /api/interviews/answer` is his yes (closes the company as Interviewing, like
his own close) or his no (remembered, never asked again); `POST /api/interviews/details` keeps the round and the
next date after a yes, or his skip. Reading the questions writes nothing; each answer is one `run_write`."""
import errno
import os
import stat
from datetime import datetime, timezone
from pathlib import Path

from outreach.api.errors import ApiProblem
from outreach.api.models.base import Wire
from outreach.interviews.folders import interview_root, SKIPPED
from fastapi import APIRouter, Depends, Request, Response

from outreach.api.db import read_conn
from outreach.api.idempotency import run_write
from outreach.api.models.base import Empty
from outreach.api.clock import Clock, get_clock
from outreach.api.models.interviews import (CallChangeWire, CallDecisionBody, CallRowWire, CallsView, InterviewAnswerBody,
                                            InterviewAnswered, InterviewDetailsBody, InterviewQuestionsView)
from outreach.api.routers import row_id
from outreach.interviews import calls, changes
from outreach.interviews.records import CHANNELS, STAGES
from outreach.api.queries import interviews as queries

router = APIRouter(prefix="/interviews", tags=["interviews"])


@router.get("", response_model=InterviewQuestionsView)
def interview_questions(request: Request) -> InterviewQuestionsView:
    """The Interviewing questions, in folder order. Never cached: the vault folders change outside the store."""
    with read_conn(request) as conn:
        return queries.questions_view(conn)


@router.post("/answer", response_model=InterviewAnswered)
def answer_interview(body: InterviewAnswerBody, request: Request) -> Response:
    return run_write(request, lambda ctx: queries.answer(ctx, body))


@router.post("/details", response_model=Empty)
def interview_details(body: InterviewDetailsBody, request: Request) -> Response:
    return run_write(request, lambda ctx: queries.details(ctx, body))


class SavedInterview(Wire):
    company_id: int
    folder: str
    round: str | None
    next_on: str | None


@router.get("/details")
def saved_interviews(request: Request) -> list[SavedInterview]:
    with read_conn(request) as conn:
        return [SavedInterview(company_id=r[0], folder=r[1], round=r[2] or None, next_on=r[3])
                for r in conn.execute("SELECT company_id, folder, round, next_on FROM interview_answer "
                                      "WHERE answer='yes' ORDER BY answered_at DESC, folder")]


class PrepFile(Wire):
    name: str
    modified_at: str


@router.get("/prep/{slug}")
def prep_files(slug: str) -> list[PrepFile]:
    missing = ApiProblem("not_found", "No such prep folder.")
    if slug.startswith(".") or slug in SKIPPED or Path(slug).name != slug or "\x00" in slug:
        raise missing
    files = []
    try:
        fd = os.open(interview_root() / slug, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        if exc.errno not in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
            raise
        raise missing from None
    try:
        def collect(directory, prefix):
            for name in sorted(os.listdir(directory)):
                if name.startswith("."):
                    continue
                info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                if stat.S_ISREG(info.st_mode):
                    stamp = datetime.fromtimestamp(info.st_mtime, timezone.utc)
                    files.append(PrepFile(name=prefix + name, modified_at=stamp.strftime("%Y-%m-%dT%H:%M:%SZ")))
                elif stat.S_ISDIR(info.st_mode):
                    child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                    try:
                        collect(child, prefix + name + "/")
                    finally:
                        os.close(child)
        collect(fd, "")
    finally:
        os.close(fd)
    return files


# What he reads for each kind of mail a call came from.
SIGNAL_LABELS = {"ats_next_steps": "Next steps email", "calendar_booked": "Booked call",
                 "calendar_invite": "Calendar invite", "slot_picked": "Your reply picking a time"}
STAGE_LABELS = {"first_call": "First call", "past_first_call": "Past the first call"}


def _call(r: calls.CallRow) -> CallRowWire:
    return CallRowWire(call_id=r.call_id, company_id=r.company_id, company_name=r.company, call_at=r.call_at,
                       call_on=calls.call_day(r.call_at) if r.call_at else None, when=calls.describe_time(r.call_at),
                       minutes=r.minutes, channel=r.channel, channel_label=CHANNELS[r.channel], stage=r.stage,
                       stage_label=STAGE_LABELS.get(r.stage, STAGES[r.stage]), signal=r.signal,
                       signal_label=SIGNAL_LABELS[r.signal], revision=r.revision)


@router.get("/calls", response_model=CallsView)
def interview_calls(request: Request, clock: Clock = Depends(get_clock)) -> CallsView:
    """Calls Knock read from his mail (migration 0030): those waiting for his Keep or Not a call, the kept ones from
    today on, and the cancels and moves waiting for his Keep or Not right (migration 0032). Never cached; reads only."""
    now = clock()
    with read_conn(request) as conn:
        return CallsView(new=[_call(r) for r in calls.pending(conn)],
                         ahead=[_call(r) for r in calls.kept_ahead(conn, now)],
                         changes=[_change(r) for r in changes.pending(conn)])


@router.post("/calls/{call_id}", response_model=Empty)
def decide_call(body: CallDecisionBody, request: Request, call_id: int = row_id()) -> Response:
    """His Keep (the call joins his interview record) or Not a call, against the call's revision."""
    def op(ctx) -> Empty:
        try:
            if body.action == "keep":
                calls.keep(ctx.conn, call_id, body.revision, now=ctx.now)
            else:
                calls.dismiss(ctx.conn, call_id, body.revision, now=ctx.now)
        except calls.CallError as err:
            raise ApiProblem(err.code, err.message) from None
        return Empty()

    return run_write(request, op)


CHANGE_LABELS = {"their_reply": "Their reply", "calendar": "Calendar notice", "booking": "Booking notice",
                 "his_reply": "Your reply proposing a new time"}


def _change(r: changes.ChangeRow) -> CallChangeWire:
    return CallChangeWire(change_id=r.change_id, company_id=r.company_id, company_name=r.company, kind=r.kind,
                          old_on=r.old_on, old_when=changes.describe_day(r.old_on), new_at=r.new_at,
                          new_on=calls.call_day(r.new_at) if r.new_at else None,
                          new_when=calls.describe_time(r.new_at) if r.new_at else None, signal=r.signal,
                          signal_label=CHANGE_LABELS[r.signal], revision=r.revision)


@router.post("/call-changes/{change_id}", response_model=Empty)
def decide_call_change(body: CallDecisionBody, request: Request, change_id: int = row_id()) -> Response:
    """His Keep (the date is cleared or moved wherever Knock holds it) or Not right, against the change's revision."""
    def op(ctx) -> Empty:
        try:
            if body.action == "keep":
                changes.keep(ctx.conn, change_id, body.revision, now=ctx.now)
            else:
                changes.dismiss(ctx.conn, change_id, body.revision, now=ctx.now)
        except calls.CallError as err:
            raise ApiProblem(err.code, err.message) from None
        return Empty()

    return run_write(request, op)
