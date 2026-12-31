"""Knock's own summary (`GET /api/summary`): one read of the numbers other tools ask for, each from the view that shows
it. Scratch store and scratch interview folders only."""
import os
from unittest import mock

from outreach.store.writes import ORPHAN_ERROR
from tests import apiseed as s
from tests.apitest import NOW, ApiCase
from tests.interviewseed import mock_root, staffed

# Written `failed` before this change; neither is a real failure.
LOCKED = ("the store is locked by another writer, so this tick stopped; the next one retries: "
          "OperationalError: database is locked")
LIMIT = ('2 failed calls in a row; last: exit 1: {"duration_api_ms":0,"stop_reason":"stop_sequence","session_id":'
         '"x","total_cost_usd":0,"usage":{"output_tokens_details":{"thinking_tokens":0},"input_tokens":0,'
         '"cache_creation_input_tokens":0,"cache_read_input_tokens":0,"output_tokens":0,"server_tool_use"...')


class SummaryTest(ApiCase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ, {"OUTREACH_INTERVIEW_DIR": str(mock_root(("corvia", None)))})
        patch.start()
        self.addCleanup(patch.stop)

    def summary(self) -> dict:
        res = self.get("/api/summary")
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def job_run(self, job, started_at, status, error="", finished_at=None):
        if status != "running":
            finished_at = finished_at or started_at
        self.conn.execute("INSERT INTO job_run(job, started_at, finished_at, status, error) VALUES (?, ?, ?, ?, ?)",
                          (job, started_at, finished_at, status, error))

    def seed(self):
        conn = self.conn
        # Replies: one waiting (unsorted), one sorted. Both came this week.
        reply = s.company(conn, "Reply Co", "working")
        waiting = s.touch(conn, s.person(conn, reply, "Ria"), "replied", reply_kind="unsorted",
                          replied_at="2026-11-10T12:00:00Z")
        s.inbound(conn, waiting, "2026-11-10T12:00:00Z")
        s.send_first(conn, waiting, "2026-11-09T15:00:00Z")  # a first email this week
        sorted_ = s.touch(conn, s.person(conn, reply, "Sam"), "replied")
        s.send_first(conn, sorted_, "2026-11-05T15:00:00Z")  # last week
        # Needs you: an item at a company he is emailing is listed; one at a plain company is a data gap.
        mailing = s.company(conn, "Mailing Co")
        s.message(conn, s.touch(conn, s.person(conn, mailing, "Mo")), 0, "drafted")
        s.review(conn, mailing, "domain_missing", created_at="2026-11-03T08:00:00Z")
        s.review(conn, s.company(conn, "Later Co"), "domain_missing", created_at="2026-11-01T08:00:00Z")
        # The Outbox: one draft (Mailing Co's) and one approved email, approved at T0 (2026-11-01).
        s.message(conn, s.touch(conn, s.person(conn, s.company(conn, "Work Co", "working"), "Al")), 0, "approved")
        # Bounces: one this week, one before it.
        bounce = s.company(conn, "Bounce Co", "working")
        s.touch(conn, s.person(conn, bounce, "Bo"), "bounced", bounced_at="2026-11-10T09:00:00Z")
        s.touch(conn, s.person(conn, bounce, "Bea"), "bounced")
        # Interviewing: one company closed as interview, one closed otherwise; Corvia's mock folder asks a question.
        s.company(conn, "Interview Co", "closed", close_reason="interview", status_at="2026-11-07T10:00:00Z")
        s.company(conn, "Referral Co", "closed", close_reason="referral")
        staffed(conn, "Corvia")
        # Jobs.
        self.job_run("read_boards", "2026-11-03T07:50:30Z", "running")  # killed a week ago: stuck
        self.job_run("read_boards", "2026-11-10T14:30:00Z", "running")  # running now, inside its bound
        self.job_run("read_boards", "2026-11-10T14:00:00Z", "ok")
        self.job_run("sender", "2026-11-09T12:00:00Z", "failed", LOCKED)  # retried by the next tick: not real
        self.job_run("sender", "2026-11-08T12:00:00Z", "failed", "the tick stopped before it finished")  # real
        self.job_run("sender", "2026-10-20T12:00:00Z", "failed", "boom")  # older than 14 days
        self.job_run("sender", "2026-11-10T15:12:00Z", "partial", LOCKED)
        self.job_run("read_postings", "2026-11-09T07:30:00Z", "failed", LIMIT)  # the Claude limit: not real
        self.job_run("read_postings", "2026-11-10T07:30:00Z", "partial", "Claude limit reached; the rest stays queued")
        self.job_run("discover", "2026-11-09T11:30:00Z", "failed", "hn: FetchError: timeout")  # real
        self.job_run("find_boards", "2026-11-01T11:30:00Z", "failed", ORPHAN_ERROR)  # a killed run closed later: real

    def test_the_summary_shape_and_knocks_own_numbers(self):
        self.seed()
        got = self.summary()
        self.assertEqual(set(got), {"schema", "as_of", "replies_waiting", "needs_you", "outbox", "this_week",
                                    "interviewing", "jobs"})
        self.assertEqual((got["schema"], got["as_of"]), (1, NOW))
        self.assertEqual(got["replies_waiting"],
                         {"count": 1, "items": [{"company": "Reply Co", "replied_at": "2026-11-10T12:00:00Z"}]})
        self.assertEqual(got["needs_you"], {"count": 1, "oldest_created_at": "2026-11-03T08:00:00Z"})
        self.assertEqual(got["outbox"], {"drafted": 1, "approved": 1, "oldest_approved_age_days": 9,
                                         "held": {"emails": 0, "companies": 0},
                                         "parked": {"emails": 0, "companies": 0}})
        self.assertEqual(got["this_week"], {
            "timezone": "America/New_York", "week_start": "2026-11-09", "week_end": "2026-11-15",
            "from_utc": "2026-11-09T05:00:00Z", "to_utc": "2026-11-16T05:00:00Z",
            "first_emails_sent": 1, "replies": 2, "bounces": 1})
        self.assertEqual(got["interviewing"], {
            "count": 1, "companies": [{"company": "Interview Co", "closed_at": "2026-11-07T10:00:00Z",
                                        "round": None, "next_on": None}],
            "open_questions": 1, "new_calls": 0, "call_changes": 0})
        jobs = got["jobs"]
        self.assertEqual((jobs["failed_14d"], jobs["stuck"]), (3, 1))
        by_job = {r["job"]: r for r in jobs["runs"] if r["job"] != "rebuild"}  # the store's install wrote a rebuild
        self.assertEqual(set(by_job), {"read_boards", "sender", "read_postings", "discover", "find_boards"})
        self.assertEqual(set(by_job["sender"]), {"job", "status", "started_at", "finished_at", "error", "late",
                                                 "failed_14d", "stuck"})
        self.assertEqual({j: (r["status"], r["failed_14d"], r["stuck"]) for j, r in by_job.items()}, {
            "read_boards": ("running", 0, 1), "sender": ("partial", 1, 0), "read_postings": ("partial", 0, 0),
            "discover": ("failed", 1, 0), "find_boards": ("failed", 1, 0)})
        self.assertEqual(by_job["sender"]["started_at"], "2026-11-10T15:12:00Z")
        self.assertIsNone(by_job["read_boards"]["finished_at"])

    def test_interviewing_counts_each_company_once_with_its_record(self):
        conn = self.conn
        keep = s.company(conn, "Brindle", "closed", close_reason="interview", status_at="2026-11-07T10:00:00Z")
        s.company(conn, "brindle ai", "removed", remove_reason="merged", merged_into=keep)
        open_ = s.company(conn, "Open Co", "candidate")
        s._insert(conn, "interview_record", {"company_id": open_, "channel": "inbound", "stage": "first_call",
                                              "source": "his outcomes file", "recorded_at": "2026-11-09T12:00:00Z"})
        got = self.summary()["interviewing"]
        # A recorded company he never closed carries its record's time, so closed_at stays a string (schema 1).
        self.assertEqual((got["count"], got["companies"]), (2, [
            {"company": "Open Co", "closed_at": "2026-11-09T12:00:00Z", "round": None, "next_on": None},
            {"company": "Brindle", "closed_at": "2026-11-07T10:00:00Z", "round": None, "next_on": None}]))
        self.assertEqual(got["count"], self.get("/api/done").json()["metrics"]["interviews"])

    def test_the_summary_agrees_with_the_pages_it_summarizes(self):
        self.seed()
        got = self.summary()
        shell = self.get("/api/shell").json()
        outbox = self.get("/api/outbox").json()
        needs_you = self.get("/api/needs-you").json()
        self.assertEqual(got["replies_waiting"]["count"], shell["unhandledReplies"])
        self.assertEqual(got["needs_you"]["count"], shell["openReviewItems"])
        self.assertEqual(got["needs_you"]["count"], sum(i["needsHim"] for i in needs_you["open"]))
        self.assertEqual(got["outbox"]["drafted"], outbox["counts"]["review"])
        self.assertEqual(got["outbox"]["drafted"], shell["draftsToReview"])
        self.assertEqual(got["outbox"]["approved"], outbox["counts"]["approved"])

    def test_an_empty_store_reads_as_zeros_and_nulls(self):
        got = self.summary()
        self.assertEqual(got["replies_waiting"], {"count": 0, "items": []})
        self.assertEqual(got["needs_you"], {"count": 0, "oldest_created_at": None})
        self.assertEqual(got["outbox"], {"drafted": 0, "approved": 0, "oldest_approved_age_days": None,
                                         "held": {"emails": 0, "companies": 0},
                                         "parked": {"emails": 0, "companies": 0}})
        self.assertEqual((got["jobs"]["failed_14d"], got["jobs"]["stuck"]), (0, 0))
        self.assertEqual([(r["job"], r["status"]) for r in got["jobs"]["runs"]], [("rebuild", "ok")])  # the install's

    def test_reading_writes_nothing(self):
        self.seed()
        before = self.conn.total_changes
        self.summary()
        self.assertEqual(self.conn.total_changes, before)
