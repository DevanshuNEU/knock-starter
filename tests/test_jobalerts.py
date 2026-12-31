"""Workday job alerts by email: the parser, the board ranking, storing an alert's jobs as postings, the hourly run and
the Mail.app read. Scratch store; every tenant and address is fictional, and nothing here sends a request (there is
no HTTP client anywhere in this path)."""
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from outreach.jobalerts.config import load_alert_config
from outreach.jobalerts.ingest import decide_waiting, ingest_mail, resolve_board, retry_waiting
from outreach.jobalerts.mailbox import ALERT_SCRIPT, AlertMail, AlertPage, MailAppAlerts
from outreach.jobalerts.parse import ParsedAlert, parse_alert, workday_link
from outreach.jobalerts.rank import careers_url, ranked_boards
from outreach.jobalerts.run import run
from outreach.sending.applescript import escape_field
from outreach.sending.mail import GmailError
from tests import apiseed as s
from tests.storetest import fresh_store

FIX = Path(__file__).resolve().parent / "fixtures" / "jobalerts"
NOW = "2026-12-22T15:00:00Z"
GOOD = "2026-11-15T12:00:00Z"


# Fixture senders use a reserved test domain so no real address sits in the repo; the reader sees Workday's own.
WORKDAY_SENDER = "@" + "myworkday.com"


def source(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8").replace("@myworkday.test", WORKDAY_SENDER)


def ms(iso: str) -> int:
    return int(datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp() * 1000)


class Parse(unittest.TestCase):
    def test_an_html_alert_gives_each_job_once_with_title_place_and_requisition(self):
        got = parse_alert(source("html_alert.eml"))
        self.assertEqual(got.result, "parsed")
        self.assertEqual([(j.token, j.path, j.req_id, j.title, j.location) for j in got.jobs], [
            ("acme.wd5/External", "/job/Santa-Clara-CA/Software-Engineer--Platform_R12345", "R12345",
             "Software Engineer, Platform", "Santa Clara, CA"),
            ("acme.wd5/External", "/details/Backend-Engineer-I_JR-00991", "JR-00991", "Backend Engineer I",
             "2 Locations"),
        ])
        self.assertEqual(got.jobs[0].url,
                         "https://acme.wd5.myworkdayjobs.com/External/job/Santa-Clara-CA/Software-Engineer--Platform_R12345")

    def test_wrapped_links_and_myworkdaysite_links_are_read(self):
        got = parse_alert(source("safelinks_alert.eml"))
        self.assertEqual(got.result, "parsed")
        self.assertEqual([(j.tenant, j.site, j.req_id, j.title, j.location) for j in got.jobs], [
            ("globex", "Globex_Careers", "2026-1182", "Software Developer", "Austin, TX"),
            ("globex", "Globex_Careers", "2026-1190", "Data Engineer", "Remote, USA"),
        ])

    def test_an_alert_with_no_readable_job_is_unparsed_and_a_receipt_is_not_an_alert(self):
        self.assertEqual(parse_alert(source("unreadable_alert.eml")).result, "unparsed")
        self.assertEqual(parse_alert(source("receipt.eml")).result, "not_alert")

    def test_a_workday_receipt_with_a_new_jobs_footer_is_not_an_alert(self):
        # Dec 22, from the live mailbox: Workday receipts whose footers point at new jobs read as unreadable alerts.
        link = "https://acme.wd5.myworkdayjobs.com/External/job/Boston-MA/Software-Engineer_R1"
        mail = ("From: Acme HR <acme" + WORKDAY_SENDER + ">\nSubject: {}\nContent-Type: text/plain\n\n"
                "We got it. Meanwhile, see new jobs at Acme: https://acme.wd5.myworkdayjobs.com/External\n{}\n")
        for subject in ("Thank you for your interest in Acme",
                        "Your application has been received for Engineer II (R-1105151)",
                        "We've received your application"):
            self.assertEqual(parse_alert(mail.format(subject, "")).result, "not_alert", subject)
            self.assertEqual(parse_alert(mail.format(subject, link)).result, "not_alert", subject)
        self.assertEqual(parse_alert(mail.format("Job alert: new jobs at Acme", "")).result, "unparsed")
        self.assertEqual(parse_alert(mail.format("Job alert: new jobs at Acme", link)).result, "parsed")

    def test_a_job_link_from_someone_else_counts_only_in_an_alert(self):
        link = "https://acme.wd5.myworkdayjobs.com/External/job/Boston-MA/Software-Engineer_R1"
        mail = f"From: Pat <pat@example.com>\nSubject: {{}}\nContent-Type: text/plain\n\nHave a look: {link}\n"
        self.assertEqual(parse_alert(mail.format("this role")).result, "not_alert")
        self.assertEqual(parse_alert(mail.format("New jobs for you")).result, "parsed")

    def test_links_that_are_not_jobs_are_not_read(self):
        for url in ("https://acme.wd5.myworkdayjobs.com/en-US/External", "https://acme.wd5.myworkdayjobs.com/External/userHome",
                    "https://example.com/job/x_R1", "https://acme.wd5.myworkdayjobs.com/External/job/../x_R1",
                    "not a link"):
            with self.subTest(url=url):
                self.assertIsNone(workday_link(url))

    def test_a_title_comes_from_the_address_when_the_link_text_is_a_button(self):
        html = ('From: a' + WORKDAY_SENDER + '\nSubject: Job alert\nContent-Type: text/html\n\n'
                '<a href="https://acme.wd1.myworkdayjobs.com/fr-FR/Careers/job/Austin-TX/Site-Reliability-Engineer_R77">'
                'View Job</a>')
        job, = parse_alert(html).jobs
        self.assertEqual((job.title, job.location, job.site), ("Site Reliability Engineer", "Austin, TX", "Careers"))

    def test_broken_mail_does_not_raise(self):
        for text in ("", "garbage", "Content-Type: multipart/mixed; boundary=x\n\n--x\nContent-Type: text/html; "
                                    "charset=nonsense\n\n<a href='https://acme.wd5.myworkdayjobs.com/E/job/B/T_R1'>T"):
            with self.subTest(text=text[:20]):
                self.assertIsInstance(parse_alert(text), ParsedAlert)


class Store(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_store()
        self.addCleanup(self.conn.close)

    def board(self, name, token, *, error="HTTP 429 from https://x", good=GOOD, read="error", status="candidate",
              created="2026-11-10T12:00:00Z"):
        company = s.company(self.conn, name, status=status)
        board = s.board(self.conn, company, ats="workday", token=token, last_read=read, error_streak=int(read == "error"))
        self.conn.execute("UPDATE board SET last_error = ?, last_good_read_at = ?, created_at = ? WHERE board_id = ?",
                          (error if read == "error" else "", good, created, board))
        return company, board

    def fitting(self, company, board, at, n=1, **decision):
        for _ in range(n):
            posting = s.posting(self.conn, company, board_id=board, first_seen_at=at)
            self.conn.execute("UPDATE posting SET list_at = ? WHERE posting_id = ?", (at, posting))
            s.decision(self.conn, posting, **decision)


class Rank(Store):
    def test_boards_knock_cannot_read_rank_by_fitting_jobs_a_month_then_by_the_latest_good_read(self):
        a = self.board("Alpha", "alpha.wd5/External")
        b = self.board("Beta", "beta.wd1/Careers", good="2026-11-20T12:00:00Z", created="2026-11-15T12:00:00Z")
        c = self.board("Gamma", "gamma.wd5/Jobs")
        self.fitting(*a, "2026-11-12T00:00:00Z", n=3)
        self.fitting(*b, "2026-11-12T00:00:00Z", n=3)
        self.fitting(*c, "2026-11-12T00:00:00Z", n=5)
        self.fitting(*c, "2026-11-12T00:00:00Z", n=4, lane="not_engineering", level_ok=0)  # not fitting
        got = ranked_boards(self.conn, top=30, window_days=90)
        self.assertEqual([x.company for x in got], ["Gamma", "Beta", "Alpha"])
        self.assertEqual([x.fitting for x in got], [5, 3, 3])
        # Alpha was first read Nov 10 and last read well Nov 15: 35 days covered (5 plus 30 looked back).
        self.assertAlmostEqual(got[2].per_month, 3 * 30 / 35)
        self.assertEqual(got[0].careers_url, "https://gamma.wd5.myworkdayjobs.com/Jobs")
        self.assertEqual([x.company for x in ranked_boards(self.conn, top=2, window_days=90)], ["Gamma", "Beta"])

    def test_readable_gone_closed_and_empty_boards_are_left_out(self):
        for name, kw in (("Read", {"read": "ok"}), ("Gone", {"error": "HTTP 422 from https://x"}),
                         ("Closed", {"status": "closed"}), ("Quiet", {})):
            company, board = self.board(name, f"{name.lower()}.wd5/External", **kw)
            if name != "Quiet":
                self.fitting(company, board, "2026-11-12T00:00:00Z")
        self.board("Never", "never.wd5/External", good=None)
        self.assertEqual(ranked_boards(self.conn, top=30, window_days=90), [])

    def test_only_the_window_before_the_last_good_read_counts(self):
        a = self.board("Alpha", "alpha.wd5/External", created="2026-06-01T00:00:00Z")
        self.fitting(*a, "2026-08-01T00:00:00Z", n=9)  # more than 90 days before Nov 15
        self.fitting(*a, "2026-11-16T00:00:00Z", n=9)  # after it
        self.fitting(*a, "2026-11-01T00:00:00Z", n=3)
        got, = ranked_boards(self.conn, top=30, window_days=90)
        self.assertEqual((got.fitting, got.per_month), (3, 1.0))

    def test_careers_url(self):
        self.assertEqual(careers_url("hpe.wd5/Jobsathpe"), "https://hpe.wd5.myworkdayjobs.com/Jobsathpe")


class Ingest(Store):
    def setUp(self):
        super().setUp()
        self.acme, self.acme_board = self.board("Acme", "acme.wd5/External")

    def ingest(self, name="html_alert.eml", mail_id="<m1@x>", at="2026-12-21T13:05:00Z"):
        return ingest_mail(self.conn, account="me@example.com", mail_id=mail_id, received_ms=ms(at),
                           parsed=parse_alert(source(name)), now=NOW)

    def postings(self):
        return self.conn.execute("SELECT source_key, title, location, url, posted_on, list_at, first_seen_at "
                                 "FROM posting WHERE board_id = ? ORDER BY posting_id", (self.acme_board,)).fetchall()

    def test_an_alert_writes_each_job_as_a_decided_posting_with_the_email_as_evidence(self):
        got = self.ingest()
        self.assertEqual((got.result, got.jobs, got.new, got.known, got.waiting), ("parsed", 2, 2, 0, 0))
        rows = self.postings()
        self.assertEqual([tuple(r)[:5] for r in rows], [
            ("workday:acme.wd5/External:/job/Santa-Clara-CA/Software-Engineer--Platform_R12345",
             "Software Engineer, Platform", "Santa Clara, CA",
             "https://acme.wd5.myworkdayjobs.com/External/job/Santa-Clara-CA/Software-Engineer--Platform_R12345",
             "2026-12-21"),
            ("workday:acme.wd5/External:/details/Backend-Engineer-I_JR-00991", "Backend Engineer I", "2 Locations",
             "https://acme.wd5.myworkdayjobs.com/External/details/Backend-Engineer-I_JR-00991", "2026-12-21"),
        ])
        # Workday's dates are trusted: the row sorts by the alert's New York day, not by when Knock read it.
        self.assertEqual(rows[0]["list_at"], "2026-12-21T05:00:00Z")
        self.assertEqual(rows[0]["first_seen_at"], NOW)
        decided = self.conn.execute("SELECT count(*) FROM decision d JOIN posting p ON p.posting_id = d.posting_id "
                                    "WHERE p.board_id = ?", (self.acme_board,)).fetchone()[0]
        self.assertEqual(decided, 2)
        evidence = self.conn.execute("SELECT mail_id, outcome, board_id FROM job_alert_job ORDER BY job_key").fetchall()
        self.assertEqual([tuple(r) for r in evidence], [("<m1@x>", "new", self.acme_board)] * 2)
        mail = self.conn.execute("SELECT result, jobs, account, received_at FROM job_alert_mail").fetchone()
        self.assertEqual(tuple(mail), ("parsed", 2, "me@example.com", "2026-12-21T13:05:00Z"))
        board = self.conn.execute("SELECT last_read, last_good_read_at FROM board WHERE board_id = ?",
                                  (self.acme_board,)).fetchone()
        self.assertEqual(tuple(board), ("error", GOOD))  # an alert is not a read of the board

    def test_the_same_requisition_is_one_posting_however_often_it_comes(self):
        self.ingest()
        before = self.conn.total_changes
        self.assertEqual(self.ingest().result, "seen")  # the same email
        self.assertEqual(self.conn.total_changes, before)
        again = self.ingest(mail_id="<m2@x>", at="2026-12-22T13:05:00Z")  # a second alert naming the same jobs
        self.assertEqual((again.new, again.known), (0, 0))
        self.assertEqual(len(self.postings()), 2)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM job_alert_mail").fetchone()[0], 2)

    def test_a_job_the_board_already_lists_is_known_by_its_requisition_whatever_its_path(self):
        pid = s.posting(self.conn, self.acme, board_id=self.acme_board)
        self.conn.execute("UPDATE posting SET source_key = ? WHERE posting_id = ?",
                          ("workday:acme.wd5/External:/job/US-Boston/Backend-Engineer-I_JR-00991", pid))
        got = self.ingest()
        self.assertEqual((got.new, got.known), (1, 1))
        row = self.conn.execute("SELECT posting_id, outcome FROM job_alert_job WHERE req_id = 'JR-00991'").fetchone()
        self.assertEqual(tuple(row), (pid, "known"))

    def test_the_board_is_matched_by_tenant_and_site(self):
        self.assertEqual(resolve_board(self.conn, "acme", "wd5", "external", NOW), self.acme_board)  # site case
        self.assertEqual(resolve_board(self.conn, "acme", "wd1", "External", NOW), self.acme_board)  # moved center
        self.assertIsNone(resolve_board(self.conn, "nobody", "wd5", "External", NOW))
        self.assertIsNone(resolve_board(self.conn, "acm", "wd5", "External", NOW))
        new = resolve_board(self.conn, "acme", "wd5", "Campus", NOW)  # a known tenant's other site: a new board
        row = self.conn.execute("SELECT company_id, ats, token, found_by FROM board WHERE board_id = ?", (new,)).fetchone()
        self.assertEqual(tuple(row), (self.acme, "workday", "acme.wd5/Campus", "careers_page"))
        self.assertEqual(resolve_board(self.conn, "acme", "wd5", "Campus", NOW), new)

    def test_a_tenant_knock_does_not_know_waits_and_is_tried_again(self):
        got = self.ingest("safelinks_alert.eml", mail_id="<g@x>")
        self.assertEqual((got.result, got.new, got.waiting), ("parsed", 0, 2))
        self.assertEqual(retry_waiting(self.conn, NOW), 0)
        company, board = self.board("Globex", "globex.wd1/Globex_Careers")
        self.assertEqual(retry_waiting(self.conn, NOW), 2)
        rows = self.conn.execute("SELECT outcome, board_id FROM job_alert_job WHERE tenant = 'globex'").fetchall()
        self.assertEqual({tuple(r) for r in rows}, {("new", board)})
        self.assertEqual(self.conn.execute("SELECT count(*) FROM posting WHERE board_id = ?", (board,)).fetchone()[0],
                         2)

    def test_an_unreadable_alert_is_kept_and_counted(self):
        got = self.ingest("unreadable_alert.eml", mail_id="<u@x>")
        self.assertEqual((got.result, got.jobs), ("unparsed", 0))
        self.assertEqual(self.conn.execute("SELECT result FROM job_alert_mail").fetchone()[0], "unparsed")

    def test_undecided_alert_postings_are_decided_later(self):
        self.ingest()
        self.conn.execute("DELETE FROM decision")
        self.assertEqual(decide_waiting(self.conn), 2)
        self.assertEqual(decide_waiting(self.conn), 0)


class FakeBox:
    address = "me@example.com"

    def __init__(self, pages=None, error=None):
        self.pages = list(pages or [])
        self.error = error
        self.reads = []

    def read(self, start, end, done=(), **kw):
        self.reads.append((start, end, sorted(done)))
        if self.error:
            raise self.error
        return self.pages.pop(0) if self.pages else AlertPage((), False)


def mail(name, mail_id, at):
    text = source(name)
    return AlertMail(mail_id=mail_id, mailbox="Inbox", received_ms=ms(at), sender="", subject="", source=text)


class Run(Store):
    def setUp(self):
        super().setUp()
        self.board("Acme", "acme.wd5/External")
        self.cfg = load_alert_config()
        self.clock = iter([])

    def go(self, box, now=NOW):
        return run(self.conn, box, self.cfg, now_fn=lambda: now)

    def place(self):
        return self.conn.execute("SELECT read_through_at, last_ok_at, last_error FROM job_alert_reader").fetchone()

    def test_a_first_run_reads_from_three_days_back_and_stores_the_alerts(self):
        box = FakeBox([AlertPage((mail("html_alert.eml", "<a@x>", "2026-12-21T13:05:00Z"),
                                  mail("receipt.eml", "<r@x>", "2026-12-22T12:00:00Z")), False)])
        report = self.go(box)
        self.assertEqual((report.mails, report.alerts, report.jobs, report.new), (2, 1, 2, 2))
        start, end, done = box.reads[0]
        self.assertEqual((start.isoformat(), end.isoformat()), ("2026-12-19T15:00:00+00:00", NOW.replace("Z", "+00:00")))
        self.assertEqual(len(box.reads), 1)
        self.assertEqual(tuple(self.place()), (NOW, NOW, ""))
        # The next run starts 48 hours before where this one ended, and skips what it read.
        box2 = FakeBox()
        self.go(box2, now="2026-12-22T16:00:00Z")
        start, end, done = box2.reads[0]
        self.assertEqual(start.isoformat(), "2026-12-20T15:00:00+00:00")
        self.assertEqual(done, ["<a@x>", "<r@x>"])

    def test_a_read_cut_short_keeps_its_place(self):
        self.conn.execute("INSERT INTO job_alert_reader(account, read_through_at) VALUES ('me@example.com', ?)",
                          ("2026-12-22T10:00:00Z",))
        box = FakeBox([AlertPage((mail("html_alert.eml", "<a@x>", "2026-12-21T13:05:00Z"),), True)])
        report = self.go(box)
        self.assertEqual(report.new, 2)
        self.assertEqual(self.place()[0], "2026-12-22T10:00:00Z")

    def test_mail_app_closed_stores_nothing_and_says_so(self):
        box = FakeBox(error=GmailError("app_closed", None, "Mail.app is not running"))
        report = self.go(box)
        self.assertIn("could not be read", report.lines()[0])
        state = self.place()
        self.assertEqual((state[1], state[2]), (None, "Mail.app is not running"))
        self.assertEqual(state[0], "2026-12-19T15:00:00Z")  # the place is set, so a long gap is still read later

    def test_a_long_gap_is_read_in_slices_each_from_where_the_last_ended(self):
        self.conn.execute("INSERT INTO job_alert_reader(account, read_through_at) VALUES ('me@example.com', ?)",
                          ("2026-12-10T15:00:00Z",))
        box = FakeBox()
        self.go(box)
        spans = [(a.isoformat()[:13], b.isoformat()[:13]) for a, b, _ in box.reads]
        self.assertEqual(spans, [("2026-12-08T15", "2026-12-11T15"), ("2026-12-11T15", "2026-12-14T15"),
                                 ("2026-12-14T15", "2026-12-17T15"), ("2026-12-17T15", "2026-12-20T15"),
                                 ("2026-12-20T15", "2026-12-22T15")])
        self.assertEqual(self.place()[0], NOW)

    def test_a_mail_that_cannot_be_stored_is_kept_as_unparsed(self):
        broken = AlertMail(mail_id="<b@x>", mailbox="Inbox", received_ms=ms("2026-12-21T13:05:00Z"), sender="",
                           subject="", source=source("html_alert.eml"))
        import outreach.jobalerts.ingest as ingest_module
        real = ingest_module._write

        def boom(*a, **k):
            raise RuntimeError("bad row")
        ingest_module._write = boom
        self.addCleanup(setattr, ingest_module, "_write", real)
        report = self.go(FakeBox([AlertPage((broken,), False)]))
        self.assertEqual(report.unparsed, 1)
        self.assertEqual(self.conn.execute("SELECT result FROM job_alert_mail").fetchone()[0], "unparsed")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM job_alert_job").fetchone()[0], 0)


class MailAppRead(unittest.TestCase):
    def test_the_script_answer_becomes_mails_and_every_value_is_an_argument(self):
        calls = []

        def runner(script, args, timeout):
            calls.append((script, list(args)))
            rec = ["alert", "Inbox", "abc@myworkday.example", "2026-12-21T08:05:00", "Acme <acme" + WORKDAY_SENDER + ">",
                   "Job Alert", source("html_alert.eml")]
            return "\t".join(escape_field(f) for f in rec) + "\nmore\n"

        box = MailAppAlerts("me@example.com", "Exchange", runner=runner)
        page = box.read(datetime(2026, 12, 20, tzinfo=timezone.utc), datetime(2026, 12, 22, tzinfo=timezone.utc),
                        ["<seen@x>"])
        self.assertTrue(page.more)
        got, = page.mails
        self.assertEqual((got.mail_id, got.mailbox, got.subject), ("<abc@myworkday.example>", "Inbox", "Job Alert"))
        self.assertEqual(parse_alert(got.source).result, "parsed")
        script, args = calls[0]
        self.assertIs(script, ALERT_SCRIPT)
        self.assertEqual(args[0], "Exchange")
        self.assertEqual(args[11:15], ["3", "Sent Items", "Drafts", "Outbox"])
        self.assertEqual(args[-1], "seen@x")
        self.assertNotIn("Exchange", ALERT_SCRIPT)

    def test_a_mailbox_it_cannot_read_fails_the_read(self):
        box = MailAppAlerts("me@example.com", "Exchange", runner=lambda *a: "error\tInbox\tnope (-1)\n")
        with self.assertRaises(GmailError):
            box.read(datetime(2026, 12, 20, tzinfo=timezone.utc), datetime(2026, 12, 22, tzinfo=timezone.utc))

    def test_the_real_runner_refuses_outside_the_live_checkout(self):
        import live_checkout
        if live_checkout.is_live():
            self.skipTest("this is the live checkout")
        with self.assertRaises(SystemExit):
            MailAppAlerts("me@example.com", "Exchange")


class Config(unittest.TestCase):
    def test_shipped_numbers(self):
        cfg = load_alert_config()
        self.assertEqual((cfg.top, cfg.window_days, cfg.first_read_days, cfg.slice_days, cfg.overlap_hours),
                         (30, 90, 3, 3, 48))
        self.assertEqual(replace(cfg, top=5).top, 5)


if __name__ == "__main__":
    unittest.main()
