"""The catch-up preview of his own sent mail (#351): read every account's Sent from a date, say what each email is,
write nothing. FakeGmail and FakeMailApp stand in for the mailboxes; addresses are fictional."""
import os
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from outreach.sending import accounts, catchup
from outreach.sending.config import load_config
from outreach.sending.fakegmail import FakeClock, FakeGmail
from outreach.sending.fakemailapp import FakeMailApp
from tests.sendtest import iso, seed_email_person, seed_sent
from tests.storetest import fresh_store, seed_company

UTC = timezone.utc
CFG = load_config()
REST, GMAIL, School = CFG.accounts
NOW = datetime(2026, 12, 17, 15, 0, tzinfo=UTC)
SINCE = "2026-12-01"


class CatchUpBase(unittest.TestCase):
    def setUp(self):
        self.db = fresh_store()
        self.rows = accounts.sync(self.db, CFG, iso(NOW))
        self.clock = FakeClock(NOW)
        self.gmail = FakeGmail(clock=self.clock, account=GMAIL.address, id_prefix="b")
        self.rest = FakeGmail(clock=self.clock, account=REST.address)
        self.mail = FakeMailApp(clock=self.clock, account=School)
        self.clients = {REST.address: self.rest, GMAIL.address: self.gmail, School.address: self.mail}

    def seed_replied(self, company: str, email: str, *, at: datetime, reply_at: datetime, account: str,
                     thread: str) -> int:
        cid = seed_company(self.db, company)
        pid = seed_email_person(self.db, cid, f"Lead at {company}", email)
        seed_sent(self.db, pid, at=at, thread=thread, rfc=thread if account == School.address else None,
                  account_id=self.rows[account].account_id)
        touch = self.db.execute("SELECT touch_id FROM touch WHERE person_id = ?", (pid,)).fetchone()[0]
        self.db.execute("UPDATE touch SET state = 'replied', replied_at = ?, reply_kind = 'unsorted' WHERE touch_id = ?",
                        (iso(reply_at), touch))
        from tests.apiseed import inbound
        inbound(self.db, touch, iso(reply_at), from_addr=email)
        return touch

    def run_catch_up(self, conn=None, **kw):
        return catchup.catch_up(conn or self.db, self.clients, SINCE, iso(NOW), apply=False, cfg=CFG, **kw)

    def seed_world(self):
        # A Gmail thread he answered by hand, and one he did not.
        sent = self.gmail.add_to_sent("lead@acme.example", "Hello", message_id="<k1@example.com>",
                                      at=NOW - timedelta(days=10), marker="<claim1@knock.local>")
        touch = self.seed_replied("Acme", "lead@acme.example", at=NOW - timedelta(days=10),
                                  reply_at=NOW - timedelta(days=8), account=GMAIL.address, thread=sent.thread_id)
        self.db.execute("UPDATE message SET gmail_message_id = ? WHERE touch_id = ?", (sent.gmail_message_id, touch))
        self.gmail.add_to_sent("lead@acme.example", "Re: Hello", message_id="<h1@example.com>",
                               at=NOW - timedelta(days=7), thread_id=sent.thread_id)
        # A school thread he answered from Sent Items.
        first = "<f1@example.example>"
        self.seed_replied("Beta", "lead@beta.example", at=NOW - timedelta(days=9), reply_at=NOW - timedelta(days=6),
                          account=School.address, thread=first)
        self.mail.store.append(self._school_reply_to(first, at=NOW - timedelta(days=5)))
        # Hand mail to a person Knock knows (no reply), and to strangers.
        cid = seed_company(self.db, "Gamma")
        seed_email_person(self.db, cid, "Lead at Gamma", "lead@gamma.example")
        self.rest.add_to_sent("lead@gamma.example", "A question", message_id="<h2@example.com>",
                              at=NOW - timedelta(days=4))
        self.mail.add_to_sent("someone@delta.example", "Hi", at=NOW - timedelta(days=12))
        self.mail.add_to_sent("other@gamma.example", "Hi", at=NOW - timedelta(days=2))
        self.gmail.add_to_sent("old@acme.example", "Long ago", message_id="<old@example.com>",
                               at=NOW - timedelta(days=40))

    def _school_reply_to(self, first: str, *, at: datetime):
        from outreach.sending.fakemailapp import Stored
        return Stored(box="Sent Items", msgid="mine1@example.example", sender=School.address,
                      to="lead@beta.example", subject="Re: Hello", sent_at=at, received_at=at,
                      headers={"Message-ID": "<mine1@example.example>", "In-Reply-To": "<r1@beta.example>",
                               "References": f"{first} <r1@beta.example>"})

class CatchUpTest(CatchUpBase):
    def test_report_groups_answered_known_unknown(self):
        self.seed_world()
        # A Knock send the store has no Gmail id for yet: its marker header still says it is Knock's.
        self.gmail.add_to_sent("lead@zeta.example", "Hello", message_id="<k2@example.com>",
                               at=NOW - timedelta(days=3), marker="<claim2@knock.local>")
        report = self.run_catch_up()
        self.assertEqual([(a.company, a.account) for a in report.answered],
                         [("Beta", "the school account"), ("Acme", f"Gmail account {self.rows[GMAIL.address].account_id}")])
        self.assertEqual(report.answered[0].their_last_reply, iso(NOW - timedelta(days=6)))
        self.assertEqual(report.answered[0].his_last_send, iso(NOW - timedelta(days=5)))
        self.assertEqual(report.known_person, {"Gamma": 1})
        self.assertEqual(sorted((u.domain, u.company) for u in report.unknown),
                         [("delta.example", None), ("gamma.example", "Gamma")])
        self.assertEqual(report.knock_sends, 1)  # the marked send is Knock's, not his
        self.assertEqual(report.errors, {})
        lines = catchup.report_lines(report)
        self.assertIn("read only, nothing saved", lines[0])
        self.assertTrue(any("Acme: they wrote" in line for line in lines))
        self.assertTrue(any("someone@delta.example" in line for line in lines))  # the terminal shows the address
        for line in lines:
            self.assertNotIn("\u2014", line)
            self.assertNotIn("\u2013", line)

    def test_dry_run_changes_nothing(self):
        self.seed_world()
        changes = self.db.total_changes
        before = list(self.db.iterdump())
        self.run_catch_up()
        self.assertEqual(self.db.total_changes, changes)
        self.assertEqual(list(self.db.iterdump()), before)

    def test_dry_run_runs_on_a_read_only_store(self):
        self.seed_world()
        path = self.db.execute("PRAGMA database_list").fetchone()["file"]
        conn = catchup.open_read_only(path)
        self.addCleanup(conn.close)
        report = self.run_catch_up(conn)
        self.assertEqual(len(report.answered), 2)
        with self.assertRaises(sqlite3.OperationalError):
            conn.execute("UPDATE touch SET answered_at = NULL")

    def test_school_account_read_in_three_day_slices(self):
        for days in (20, 11, 7, 3, 1):
            self.mail.add_to_sent(f"p{days}@far.example", "Hi", at=NOW - timedelta(days=days))
        report = self.run_catch_up()
        self.assertEqual(report.read["the school account"], 4)  # the one 20 days back is before Dec 1
        slices = [(lo, hi) for lo, hi in self.mail.sent_windows]
        self.assertGreaterEqual(len(slices), 5)
        for lo, hi in slices:
            self.assertLessEqual(hi - lo, timedelta(days=3))
        self.assertEqual(slices[0][0], datetime(2026, 12, 1, tzinfo=UTC))
        self.assertEqual(slices[-1][1], NOW)

    def test_a_failed_read_is_named_and_never_reads_as_no_mail(self):
        self.mail.closed = True
        report = self.run_catch_up()
        self.assertIn("the school account", report.errors)
        self.assertTrue(any("not fully read" in line for line in catchup.report_lines(report)))

    def test_apply_records_what_the_preview_showed(self):
        self.seed_world()
        report = catchup.catch_up(self.db, self.clients, SINCE, iso(NOW), apply=True, cfg=CFG)
        self.assertTrue(report.applied)
        statuses = sorted(r[0] for r in self.db.execute("SELECT status FROM own_sent"))
        self.assertEqual(statuses, ["answered", "answered", "known_person", "unknown", "unknown"])
        again = catchup.catch_up(self.db, self.clients, SINCE, iso(NOW), apply=True, cfg=CFG)
        self.assertEqual(again.read, {"Gmail account 1": 0, f"Gmail account {self.rows[GMAIL.address].account_id}": 0,
                                      "the school account": 0})  # recorded mail is skipped next time


class CatchUpApplyTest(CatchUpBase):
    """Phase 3 (#354): the catch-up lands. Each email is its own short write, so the sender's tick is never held, and
    a second run changes nothing."""

    def apply(self):
        return catchup.catch_up(self.db, self.clients, SINCE, iso(NOW), apply=True, cfg=CFG)

    def test_apply_marks_the_answered_replies_so_they_stop_waiting(self):
        from outreach.api.queries.replies import waiting_count
        self.seed_world()
        self.assertEqual(waiting_count(self.db), 2)
        report = self.apply()
        self.assertEqual(waiting_count(self.db), 0)
        self.assertEqual(report.saved, 5)
        lines = catchup.report_lines(report)
        self.assertIn("saved", lines[0])
        self.assertTrue(any("5 new emails saved" in line for line in lines))

    def test_apply_is_one_short_transaction_per_email(self):
        self.seed_world()
        begins: list[str] = []
        self.db.set_trace_callback(lambda sql: begins.append(sql) if sql.startswith("BEGIN") else None)
        self.addCleanup(self.db.set_trace_callback, None)
        self.apply()
        self.assertEqual(len(begins), 5)  # five emails recorded, five transactions; none holds the mailbox reads

    def test_catchup_twice_writes_nothing_new(self):
        self.seed_world()
        self.apply()
        changes = self.db.total_changes
        before = list(self.db.iterdump())
        again = self.apply()
        self.assertEqual(self.db.total_changes, changes)
        self.assertEqual(list(self.db.iterdump()), before)
        self.assertEqual(again.saved, 0)

    def test_apply_beside_the_live_read_records_nothing_twice(self):
        from outreach.sending import own_mail
        self.seed_world()
        acct = self.rows[School.address].account_id
        read = own_mail.read_own_sent(self.mail, acct, "", set(), now=NOW, since=NOW - timedelta(days=3))
        own_mail.apply_own_read(self.db, read, iso(NOW))  # the live read got the newest school email first
        self.assertEqual(self.db.execute("SELECT count(*) FROM own_sent").fetchone()[0], 1)
        self.apply()
        rows = self.db.execute("SELECT account_id, msg_id, count(*) FROM own_sent GROUP BY 1, 2").fetchall()
        self.assertEqual(len(rows), 5)
        self.assertTrue(all(r[2] == 1 for r in rows))

    def test_a_busy_store_stops_the_apply_and_says_run_it_again(self):
        from outreach.sending import own_mail
        self.seed_world()
        real, calls = own_mail.record_own, []

        def flaky(conn, *args):
            calls.append(1)
            if len(calls) == 3:
                raise sqlite3.OperationalError("database is locked")
            return real(conn, *args)

        with mock.patch.object(own_mail, "record_own", flaky):
            report = self.apply()
        self.assertEqual(report.saved, 2)  # the two before the busy one stay saved
        self.assertIn("run the same command again", report.errors["the store"])
        self.assertFalse(self.db.in_transaction)
        again = self.apply()
        self.assertEqual(again.saved, 3)
        self.assertEqual(again.errors, {})


if __name__ == "__main__":
    unittest.main()
