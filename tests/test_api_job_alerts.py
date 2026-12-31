"""Set up job alerts on the API: `GET /api/job-alerts` lists the Workday boards Knock cannot read with his ticks and
what the alert reader read; `POST /api/job-alerts/{board_id}` is his tick. Never in the Needs you badge. Scratch
store; every tenant is fictional."""
from outreach.sending.config import load_config
from tests import apiseed as s
from tests.apitest import NOW, ApiCase

GOOD = "2026-11-05T12:00:00Z"


class JobAlertsApiTest(ApiCase):
    def setUp(self):
        super().setUp()
        self.mailbox = next(a.address for a in load_config().accounts if a.kind == "mailapp")
        self.boards = {}
        for name, n in (("Acme", 4), ("Globex", 9)):
            company = s.company(self.conn, name)
            board = s.board(self.conn, company, ats="workday", token=f"{name.lower()}.wd5/External",
                            last_read="error", error_streak=3)
            self.conn.execute("UPDATE board SET last_error = 'HTTP 429 from https://x', last_good_read_at = ?, "
                              "created_at = ? WHERE board_id = ?", (GOOD, "2026-11-01T00:00:00Z", board))
            for _ in range(n):
                posting = s.posting(self.conn, company, board_id=board, first_seen_at="2026-11-03T00:00:00Z")
                s.decision(self.conn, posting)
            self.boards[name] = board

    def test_the_boards_come_by_jobs_a_month_with_the_mailbox_to_sign_up_with(self):
        res = self.get("/api/job-alerts")
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["mailbox"], self.mailbox)
        self.assertEqual([(b["company"], b["careersUrl"], b["jobsPerMonth"], b["setAt"], b["jobsFound"])
                          for b in body["boards"]], [
            ("Globex", "https://globex.wd5.myworkdayjobs.com/External", 8, None, 0),
            ("Acme", "https://acme.wd5.myworkdayjobs.com/External", 3, None, 0),
        ])
        self.assertEqual((body["setCount"], body["jobsPerMonth"]), (0, 11))
        self.assertEqual(body["reader"], {"lastReadAt": None, "lastError": "", "emails": 0, "jobs": 0,
                                          "newPostings": 0, "unparsed": 0, "waiting": 0})

    def test_a_tick_is_kept_and_can_be_taken_back(self):
        board = self.boards["Acme"]
        res = self.post(f"/api/job-alerts/{board}", {"set": True})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json(), {"boardId": board, "setAt": NOW})
        self.now = "2026-11-11T09:00:00Z"
        self.build()
        self.assertEqual(self.post(f"/api/job-alerts/{board}", {"set": True}).json()["setAt"], NOW)  # first tick stands
        body = self.get("/api/job-alerts").json()
        self.assertEqual(body["setCount"], 1)
        self.assertEqual(next(b for b in body["boards"] if b["boardId"] == board)["setAt"], NOW)
        self.assertEqual(self.post(f"/api/job-alerts/{board}", {"set": False}).json(), {"boardId": board, "setAt": None})
        self.assertEqual(self.get("/api/job-alerts").json()["setCount"], 0)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM job_alert_setup").fetchone()[0], 1)

    def test_a_board_that_is_not_workday_is_not_found(self):
        other = s.board(self.conn, s.company(self.conn, "Lev"), ats="lever")
        for board in (other, 999999):
            res = self.post(f"/api/job-alerts/{board}", {"set": True})
            self.assertEqual(res.status_code, 404, res.text)
        self.assertEqual(self.post(f"/api/job-alerts/{self.boards['Acme']}", {"set": "yes"}).status_code, 400)

    def test_reading_writes_nothing_and_the_needs_you_badge_never_counts_it(self):
        before = self.conn.total_changes
        self.get("/api/job-alerts")
        self.assertEqual(self.conn.total_changes, before)
        self.assertEqual(self.get("/api/shell").json()["openReviewItems"], 0)
        self.assertEqual(self.get("/api/needs-you").json()["open"], [])

    def test_the_reader_counts_what_the_alerts_brought(self):
        self.conn.execute("INSERT INTO job_alert_mail(mail_id, account, received_at, result, jobs, read_at) VALUES "
                          "('<a@x>', 'm', ?, 'parsed', 1, ?), ('<b@x>', 'm', ?, 'unparsed', 0, ?), "
                          "('<c@x>', 'm', ?, 'not_alert', 0, ?)", (NOW,) * 6)
        posting = s.posting(self.conn, s.company(self.conn, "P"), board_id=self.boards["Acme"])
        self.conn.execute("INSERT INTO job_alert_job(job_key, tenant, token, req_id, title, url, mail_id, board_id, "
                          "posting_id, outcome, seen_at) VALUES ('acme/external/r1', 'acme', 'acme.wd5/External', 'R1', "
                          "'SWE', 'https://x', '<a@x>', ?, ?, 'new', ?), ('zed/x/r2', 'zed', 'zed.wd1/X', 'R2', 'SWE', "
                          "'https://y', '<a@x>', NULL, NULL, 'no_board', ?)", (self.boards["Acme"], posting, NOW, NOW))
        self.conn.execute("INSERT INTO job_alert_reader(account, read_through_at, last_run_at, last_ok_at, last_error) "
                          "VALUES (?, ?, ?, ?, '')", (self.mailbox, NOW, NOW, NOW))
        body = self.get("/api/job-alerts").json()
        self.assertEqual(body["reader"], {"lastReadAt": NOW, "lastError": "", "emails": 2, "jobs": 2,
                                          "newPostings": 1, "unparsed": 1, "waiting": 1})
        self.assertEqual(next(b for b in body["boards"] if b["company"] == "Acme")["jobsFound"], 1)

    def test_a_receipt_stored_as_unreadable_before_the_fix_is_not_counted(self):
        # Dec 22: the first live read kept two Workday receipts as alerts it could not read.
        self.conn.execute("INSERT INTO job_alert_mail(mail_id, account, received_at, subject, result, jobs, read_at) "
                          "VALUES ('<r1@x>', 'm', ?, 'Thank you for your interest in Acme', 'unparsed', 0, ?), "
                          "('<r2@x>', 'm', ?, 'Your application has been received for Engineer II', 'unparsed', 0, ?), "
                          "('<u@x>', 'm', ?, 'Your job alert has new matches', 'unparsed', 0, ?)", (NOW,) * 6)
        reader = self.get("/api/job-alerts").json()["reader"]
        self.assertEqual((reader["emails"], reader["unparsed"]), (1, 1))
