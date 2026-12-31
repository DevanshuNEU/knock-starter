"""Interviewing (#349): the questions for the Jobs page and his answers, mapped to the API's models and errors."""
import sqlite3

from outreach.api.errors import ApiProblem
from outreach.api.idempotency import WriteCtx
from outreach.api.models.base import Empty
from outreach.api.queries.company_writes import close_company
from outreach.api.models.interviews import (InterviewAnswerBody, InterviewAnswered, InterviewChoice,
                                            InterviewDetailsBody, InterviewQuestion, InterviewQuestionsView)
from outreach.interviews import answers
from outreach.interviews.match import match_mock
from outreach.interviews.folders import interview_root, read_mock_companies
from outreach.interviews.questions import list_questions


def questions_view(conn: sqlite3.Connection) -> InterviewQuestionsView:
    return InterviewQuestionsView(questions=[
        InterviewQuestion(folder=q.folder, step=q.step, text=q.text,
                          choices=[InterviewChoice(company_id=c.company_id, name=c.name, detail=c.detail)
                                   for c in q.choices])
        for q in list_questions(conn, interview_root())])


def interview_closer(conn: sqlite3.Connection, now: str, event_key):
    """His yes closes the company the way his own close with reason interview does (`close_company`)."""
    def close(company_id: int, note: str) -> None:
        revision = conn.execute("SELECT revision FROM company WHERE company_id = ?", (company_id,)).fetchone()[0]
        close_company(conn, company_id, "interview", note, "owner", now, revision=revision, event_key=event_key)
    return close


def answer(ctx: WriteCtx, body: InterviewAnswerBody) -> InterviewAnswered:
    try:
        result = answers.answer(ctx.conn, interview_root(), body.folder, body.company_id, now=ctx.now,
                                event_key=ctx.event_key, close=interview_closer(ctx.conn, ctx.now, ctx.event_key))
    except answers.InterviewError as err:
        raise ApiProblem(err.code, err.message) from None
    return InterviewAnswered(closed=result.closed)


def details(ctx: WriteCtx, body: InterviewDetailsBody) -> Empty:
    # A company marked interviewing on Done may predate the folder questions.
    # Only attach its real folder on Add date and only for an unambiguous match.
    if body.next_on and not body.skip and not ctx.conn.execute(
            "SELECT 1 FROM interview_answer WHERE folder = ?", (body.folder,)).fetchone():
        mock = next((m for m in read_mock_companies(interview_root()) if m.slug == body.folder), None)
        candidates = match_mock(ctx.conn, mock).candidates if mock else []
        if len(candidates) == 1:
            ctx.conn.execute("""
                INSERT INTO interview_answer(folder, answer, company_id, answered_at)
                SELECT ?, 'yes', company_id, ? FROM company
                WHERE company_id = ? AND status = 'closed' AND close_reason = 'interview'
                AND NOT EXISTS (SELECT 1 FROM interview_answer WHERE company_id = company.company_id)
            """, (body.folder, ctx.now, candidates[0]))
    try:
        answers.save_details(ctx.conn, body.folder, round_=body.round, next_on=body.next_on, skip=body.skip,
                             now=ctx.now, event_key=ctx.event_key)
    except answers.InterviewError as err:
        raise ApiProblem(err.code, err.message) from None
    return Empty()
