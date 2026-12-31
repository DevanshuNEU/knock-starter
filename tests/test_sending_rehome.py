"""Follow-ups for the resting account's threads (#9 ruling 2026-11-26): `reopen_resting` and what a new-thread
follow-up does in the sender, the checks, the sync and the inbound read."""
import dataclasses
import json
import os
import random
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from outreach.drafts.checks import DraftInput, run_checks
from outreach.h1b import lookup
from outreach.sending import accounts, claim, inbound, queue, signals
from outreach.sending import calendar as cal
from outreach.sending.config import load_config
from outreach.sending.fakegmail import FakeClock, FakeGmail
from outreach.sending.followups import lapse_followups, sync_followups
from outreach.sending.rehome import reopen_resting
from outreach.store.writes import append_event
from tests.sendtest import APPROVED_TO, MON, iso, prove, seed_email_person, seed_message, seed_sent, solo
from tests.storetest import fresh_store, seed_company

CFG = load_config()  # the shipped shape: account 1 rests, account 2 sends the general lane, account 3 the sponsor lane
GENERAL = CFG.accounts[1].address
SPONSOR = CFG.accounts[2].address
NOW = "2026-11-26T15:00:00Z"
TODAY = date(2026, 11, 26)  # a Thursday: the first due date is the next business day (tests have no holidays)
FIRST_DUE = "2026-11-27"
LIST = ("# H-1B approvals by company\n\nBuilt 2026-11-14 from USCIS's H-1B Employer Data Hub.\n\n"
        "| Company | FY2025 | Trend | USCIS name |\n| --- | --- | --- | --- |\n| Sponsor Co | 15 | steady | SPONSOR CO INC |\n")


class Base(unittest.TestCase):
    def setUp(self):
        self.db = fresh_store()
        self.addCleanup(self.db.close)
        self.db.execute("PRAGMA fullfsync = ON")
        accounts.sync(self.db, CFG, NOW)  # account ids 1, 2, 3 in config order
        folder = Path(tempfile.mkdtemp(prefix="outreach-h1b-test-"))
        patch = mock.patch.dict(os.environ, {"OUTREACH_H1B_DIR": str(folder)})
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(lookup.forget)
        self.h1b_dir = folder
        self.set_list(LIST)
        self.sponsor_co = seed_company(self.db, "Sponsor Co")
        self.general_co = seed_company(self.db, "Plain Co")
        self.n = 0

    def set_list(self, text):
        (self.h1b_dir / "companies.md").write_text(text, encoding="utf-8")
        lookup.forget()

    def resting(self, company=None, *, sent="2026-11-04T15:00:00Z", skipped="rule", thread=None):
        """A touch as migration 0018 left it: first email from account 1, the follow-up skipped by the rule (or by
        `skipped` = "him", or never planned with "none"), and the touch closed no_reply. Returns the touch id."""
        self.n += 1
        person = seed_email_person(self.db, company or self.general_co, f"P{self.n}", f"p{self.n}@acme.test")
        seed_sent(self.db, person, at=sent, account_id=1, thread=thread or f"old-thread-{self.n}")
        touch = self.db.execute("SELECT touch_id FROM touch WHERE person_id = ?", (person,)).fetchone()[0]
        if skipped != "none":
            mid = self.db.execute(
                "INSERT INTO message(touch_id, seq, state, due_on, saved_by, created_at, updated_at) "
                "VALUES (?, 1, 'planned', '2026-11-13', 'sender', ?, ?)", (touch, sent, sent)).lastrowid
            self.db.execute("UPDATE message SET state = 'skipped', subject = '(skipped: follow-up rule changed)', "
                            "body = '(skipped: follow-up rule changed)' WHERE message_id = ?", (mid,))
            if skipped == "rule":
                append_event(self.db, entity="message", entity_id=mid, company_id=self.general_co, kind="skipped",
                             actor="system", at=NOW, idempotency_key=f"skipped_rule_changed:{mid}",
                             detail={"reason": "rule_changed", "ruling": "multi-sender 2026-11-12"})
            else:
                append_event(self.db, entity="message", entity_id=mid, company_id=self.general_co, kind="skipped",
                             actor="owner", at=NOW, idempotency_key=f"his:{mid}", detail={"seq": 1})
        self.db.execute("UPDATE touch SET state = 'closed', close_reason = 'no_reply', closed_at = ? "
                        "WHERE touch_id = ?", ("2026-11-20T05:00:00Z", touch))
        return touch

    def reopen(self, **kw):
        return reopen_resting(self.db, kw.pop("cfg", CFG), today=TODAY, now=NOW, **kw)

    def touch(self, touch_id):
        return self.db.execute("SELECT * FROM touch WHERE touch_id = ?", (touch_id,)).fetchone()

    def followup(self, touch_id):
        return self.db.execute("SELECT * FROM message WHERE touch_id = ? AND seq = 1", (touch_id,)).fetchone()

    def snapshot(self):
        return [tuple(r) for r in self.db.execute(
            "SELECT 'touch', touch_id, state, account_id, revision FROM touch UNION ALL "
            "SELECT 'message', message_id, state, touch_id, revision FROM message UNION ALL "
            "SELECT 'event', COUNT(*), '', 0, 0 FROM event UNION ALL "
            "SELECT 'pin', company_id, '', account_id, 0 FROM company_sender")]


class ReopenTest(Base):
    def test_a_sponsor_company_goes_to_the_example_account_and_any_other_to_gmail(self):
        a = self.resting(self.sponsor_co)
        b = self.resting(self.general_co)
        report = self.reopen()
        self.assertEqual([(r.touch_id, r.to_account_id, r.lane) for r in report.reopened],
                         [(a, 3, "sponsor"), (b, 2, "general")])
        for touch_id, account in ((a, 3), (b, 2)):
            t, m = self.touch(touch_id), self.followup(touch_id)
            self.assertEqual((t["state"], t["close_reason"], t["closed_at"], t["account_id"]),
                             ("open", None, None, account))
            self.assertEqual(t["rehomed_at"], NOW)
            self.assertEqual((m["state"], m["new_thread"], m["due_on"]), ("planned", 1, FIRST_DUE))
            self.assertEqual(m["subject"], "")
        pins = dict(self.db.execute("SELECT company_id, account_id FROM company_sender").fetchall())
        self.assertEqual((pins[self.sponsor_co], pins[self.general_co]), (3, 2))

    def test_the_first_email_stays_what_it_was_and_the_old_thread_is_kept_on_an_event(self):
        touch = self.resting(self.general_co, thread="old-thread-x")
        before = self.touch(touch)
        self.reopen()
        after = self.touch(touch)
        self.assertEqual((after["first_sent_at"], after["first_rfc_id"], after["gmail_thread_id"]),
                         (before["first_sent_at"], before["first_rfc_id"], "old-thread-x"))
        first = self.db.execute("SELECT state, sent_at FROM message WHERE touch_id = ? AND seq = 0", (touch,)).fetchone()
        self.assertEqual(first["state"], "sent")
        event = self.db.execute("SELECT actor, detail FROM event WHERE entity = 'touch' AND entity_id = ? "
                                "AND kind = 'reopened'", (touch,)).fetchone()
        detail = json.loads(event["detail"])
        self.assertEqual((event["actor"], detail["from_account_id"], detail["to_account_id"],
                          detail["previous_thread"], detail["lane"]), ("rules", 1, 2, "old-thread-x", "general"))

    def test_a_dry_run_writes_nothing_and_reports_the_same(self):
        self.resting(self.sponsor_co)
        self.resting(self.general_co)
        before = self.snapshot()
        report = self.reopen(apply=False)
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(report.dry_run)
        self.assertEqual(report.by_account(), {3: 1, 2: 1})
        self.assertEqual([(r.touch_id, r.to_account_id, r.due_on) for r in self.reopen().reopened],
                         [(r.touch_id, r.to_account_id, r.due_on) for r in report.reopened])

    def test_running_twice_reopens_nothing_the_second_time(self):
        self.resting()
        self.assertEqual(len(self.reopen().reopened), 1)
        snap = self.snapshot()
        self.assertEqual(self.reopen().reopened, [])
        self.assertEqual(self.snapshot(), snap)

    def test_follow_ups_fall_due_per_account_per_business_day_oldest_first(self):
        touches = [self.resting(sent=f"2026-11-0{d}T15:00:00Z") for d in (2, 3, 4, 5, 6)]
        self.reopen(per_day=2)
        due = [self.followup(t)["due_on"] for t in touches]
        want = [cal.add_business_days(TODAY, n, CFG).isoformat() for n in (1, 1, 2, 2, 3)]
        self.assertEqual(due, want)
        self.assertEqual(due[0], FIRST_DUE)

    def test_the_two_lanes_count_their_own_days(self):
        a = [self.resting(self.sponsor_co) for _ in range(2)]
        b = [self.resting(self.general_co) for _ in range(2)]
        self.reopen(per_day=2)
        self.assertEqual({self.followup(t)["due_on"] for t in a + b}, {FIRST_DUE})

    def test_a_company_pinned_to_a_sending_account_keeps_it(self):
        accounts.pin(self.db, self.sponsor_co, 2, by="rule", now=NOW)  # a colleague was emailed from Gmail
        touch = self.resting(self.sponsor_co)
        self.reopen()
        self.assertEqual(self.touch(touch)["account_id"], 2)

    def test_a_pin_to_the_resting_account_does_not_count(self):
        accounts.pin(self.db, self.sponsor_co, 1, by="import", now=NOW)
        touch = self.resting(self.sponsor_co)
        self.reopen()
        self.assertEqual(self.touch(touch)["account_id"], 3)
        self.assertEqual(self.db.execute("SELECT account_id FROM company_sender WHERE company_id = ?",
                                         (self.sponsor_co,)).fetchone()[0], 3)

    def test_sponsorship_yes_puts_a_company_in_the_sponsor_lane(self):
        self.db.execute("INSERT INTO evidence(company_id, fact, value, confidence, source_kind, observed_on, "
                        "recorded_at) VALUES (?, 'sponsorship', 'yes', 'estimate', 'linkedin', '2026-11-01', ?)",
                        (self.general_co, NOW))
        touch = self.resting(self.general_co)
        self.reopen()
        self.assertEqual(self.touch(touch)["account_id"], 3)

    def test_with_no_h1b_list_a_company_is_left_alone_not_guessed(self):
        (self.h1b_dir / "companies.md").unlink()
        lookup.forget()
        touch = self.resting(self.general_co)
        report = self.reopen()
        self.assertEqual((report.reopened, report.skipped), ([], [(touch, "lane_unknown")]))
        self.assertEqual(self.touch(touch)["state"], "closed")

    def test_a_touch_with_no_follow_up_row_and_no_stop_is_reopened(self):
        touch = self.resting(skipped="none")
        self.reopen()
        self.assertEqual(self.touch(touch)["state"], "open")
        self.assertEqual(self.followup(touch)["new_thread"], 1)

    def test_who_is_left_alone(self):
        def stop(touch_id, why):
            person = self.db.execute("SELECT person_id FROM touch WHERE touch_id = ?", (touch_id,)).fetchone()[0]
            company = self.db.execute("SELECT company_id FROM person WHERE person_id = ?", (person,)).fetchone()[0]
            if why == "no_go":
                self.db.execute("INSERT INTO no_go(person_id, reason, source, note, created_at) "
                                "VALUES (?, 'other', 'owner', 'n', ?)", (person, NOW))
            elif why == "replied_elsewhere":
                self.db.execute("INSERT INTO outreach_touch(person_id, company_id, channel, sent_at, replied_at, "
                                "reply_kind, created_at, updated_at) VALUES (?, ?, 'linkedin_request', ?, ?, "
                                "'interested', ?, ?)", (person, company, NOW, NOW, NOW, NOW))
            elif why == "bounced_before":
                self.db.execute("INSERT INTO bounced_address(address, first_seen_at, source) "
                                "VALUES ((SELECT email FROM person WHERE person_id = ?), ?, 'marked')", (person, NOW))
            elif why == "no_email":
                self.db.execute("UPDATE person SET email = NULL WHERE person_id = ?", (person,))
            elif why == "company_closed":
                self.db.execute("UPDATE company SET status = 'closed', close_reason = 'no_sponsorship' WHERE company_id = ?", (company,))
        for why in ("no_go", "bounced_before"):
            touch = self.resting()
            stop(touch, why)
            self.reopen()
            self.assertEqual(self.touch(touch)["state"], "closed", why)
        closed = seed_company(self.db, "Closed Co")
        touch = self.resting(closed)
        stop(touch, "company_closed")
        self.reopen()
        self.assertEqual(self.touch(touch)["state"], "closed")

    def test_his_own_skip_a_stop_and_a_follow_up_already_sent_are_left_alone(self):
        his = self.resting(skipped="him")
        stopped = self.resting(skipped="none")
        append_event(self.db, entity="touch", entity_id=stopped, company_id=self.general_co, kind="skipped_by_sender",
                     actor="sender", at=NOW, idempotency_key="stop1", detail={"reason": "company_closed", "seq": 1})
        done = self.resting(skipped="none")
        seed_sent(self.db, self.db.execute("SELECT person_id FROM touch WHERE touch_id = ?", (done,)).fetchone()[0],
                  at="2026-11-12T15:00:00Z", seq=1)
        report = self.reopen()
        self.assertEqual(report.reopened, [])
        self.assertEqual({self.touch(t)["state"] for t in (his, stopped, done)}, {"closed"})

    def test_a_touch_whose_account_still_sends_is_not_this_rules(self):
        touch = self.resting()
        self.db.execute("UPDATE touch SET account_id = 2 WHERE touch_id = ?", (touch,))
        self.assertEqual(self.reopen().reopened, [])

    def test_a_reopened_follow_up_keeps_its_date_and_does_not_lapse(self):
        touch = self.resting()
        self.reopen()
        one = dataclasses.replace(CFG, followup_business_days=(7,))
        self.assertEqual(sync_followups(self.db, one, now=NOW), 0)
        self.assertEqual(self.followup(touch)["due_on"], FIRST_DUE)
        self.assertEqual(lapse_followups(self.db, TODAY, one, now=NOW), 0)
        self.assertIsNotNone(self.followup(touch))

    def test_a_reopened_touch_does_not_count_in_the_new_accounts_bounce_rate(self):
        for _ in range(3):
            self.resting(self.general_co)
        self.reopen()
        self.assertEqual(signals.bounce_rate_last_100(self.db, 2), (0, 0))
        self.assertEqual(signals.bounce_rate_last_100(self.db, 1), (0, 0))  # the old touches left account 1 as well


class SendTest(Base):
    """A new-thread follow-up from the lane's account, end to end on a fake Gmail."""

    def setUp(self):
        super().setUp()
        self.clock = FakeClock(MON)
        prove(self.db, 2)
        self.gmail = FakeGmail(clock=self.clock, account=GENERAL, id_prefix="b",
                               reconcile_after_minutes=CFG.reconcile_after_minutes)

    def approved_followup(self, touch_id):
        mid = self.followup(touch_id)["message_id"]
        first = self.db.execute("SELECT subject FROM message WHERE touch_id = ? AND seq = 0", (touch_id,)).fetchone()[0]
        self.db.execute("UPDATE message SET state = 'drafted', subject = ?, body = 'Hi, I wrote earlier about the role.' "
                        "WHERE message_id = ?", (f"Following up: {first}", mid))
        self.db.execute(f"UPDATE message SET state = 'approved', {APPROVED_TO}, approved_at = ?, due_on = ? WHERE message_id = ?",
                        (iso(self.clock()), iso(self.clock())[:10], mid))
        return mid

    def send(self, mid):
        account = accounts.sync(self.db, CFG, iso(self.clock()))[GENERAL]
        q = next(q for q in queue.load_queue(self.db, CFG) if q.message_id == mid)
        return claim.send_one(self.db, self.gmail, q, CFG, now=iso(self.clock()), clock=self.clock,
                              rng=random.Random(1), account=account)

    def test_it_goes_out_as_a_new_email_and_its_thread_becomes_the_touchs(self):
        touch = self.resting(self.general_co, thread="old-thread-1")
        self.reopen()
        mid = self.approved_followup(touch)
        before = self.touch(touch)
        self.assertEqual(self.send(mid), "sent")
        out, sent, _ = self.gmail.sent[0]
        self.assertEqual((out.thread_id, out.in_reply_to, out.references), (None, None, ()))
        self.assertTrue(out.subject.startswith("Following up: "))
        after = self.touch(touch)
        self.assertEqual(after["gmail_thread_id"], sent.thread_id)
        self.assertNotEqual(after["gmail_thread_id"], "old-thread-1")
        self.assertEqual((after["first_rfc_id"], after["first_sent_at"]), (before["first_rfc_id"], before["first_sent_at"]))
        self.assertEqual(self.db.execute("SELECT state FROM message WHERE message_id = ?", (mid,)).fetchone()[0], "sent")

    def test_it_counts_toward_the_sending_accounts_day(self):
        touch = self.resting(self.general_co)
        self.reopen()
        mid = self.approved_followup(touch)
        self.send(mid)
        self.assertEqual(signals.sends_on(self.db, 2, cal.ny_date(self.clock(), CFG), CFG), 1)

    def test_an_ordinary_follow_up_still_replies_in_its_thread(self):
        cfg = solo(CFG)
        db = fresh_store()
        self.addCleanup(db.close)
        db.execute("PRAGMA fullfsync = ON")
        prove(db)
        person = seed_email_person(db, seed_company(db), "P", "p@acme.test")
        seed_sent(db, person, at=MON)
        mid = seed_message(db, person, state="approved", seq=1, subject="Re: Hello 1", body="Hi again")
        q = next(q for q in queue.load_queue(db, cfg) if q.message_id == mid)
        out = claim.outgoing_for(db, q, cfg, "<x@gmail.com>", accounts.primary(db, cfg))
        self.assertTrue(out.thread_id)

    def test_a_reply_on_the_old_thread_still_finds_the_touch(self):
        """The first email goes from account 1 (which sends in this test's config), the touch is reopened on
        another account, and the person answers the old thread: account 1's read matches it by Message-ID."""
        old_cfg = solo(CFG)
        db_clock = FakeClock(MON)
        old_gmail = FakeGmail(clock=db_clock, reconcile_after_minutes=CFG.reconcile_after_minutes)
        prove(self.db)
        person = seed_email_person(self.db, self.general_co, "Pat", "pat@acme.test")
        mid = seed_message(self.db, person, subject="Hello Pat")
        q = next(q for q in queue.load_queue(self.db, old_cfg) if q.message_id == mid)
        claim.send_one(self.db, old_gmail, q, old_cfg, now=iso(db_clock()), clock=db_clock, rng=random.Random(2),
                       account=accounts.primary(self.db, old_cfg))
        first_sent = old_gmail.sent[-1][1]
        touch = self.db.execute("SELECT touch_id FROM touch WHERE person_id = ?", (person,)).fetchone()[0]
        self.db.execute("DELETE FROM message WHERE touch_id = ? AND seq >= 1", (touch,))
        self.db.execute("UPDATE touch SET state = 'closed', close_reason = 'no_reply', closed_at = ? "
                        "WHERE touch_id = ?", ("2026-11-20T05:00:00Z", touch))
        report = self.reopen()
        self.assertEqual([r.touch_id for r in report.reopened], [touch])
        self.assertEqual(self.touch(touch)["account_id"], 2)
        account_one = accounts.sync(self.db, CFG, NOW)[CFG.accounts[0].address]

        def read_account_one():
            read = inbound.read_inbound(self.db, old_gmail, account_one, cfg=CFG, now=db_clock())
            return inbound.apply_inbound(self.db, read, account_one, now=db_clock(), cfg=CFG, notify=lambda *a: None)
        read_account_one()  # account 1 has a history cursor, as it does live
        old_gmail.deliver_reply(first_sent, "pat@acme.test")
        counts = read_account_one()
        self.assertEqual(counts["replies"], 1)
        self.assertEqual(self.touch(touch)["state"], "replied")
        self.assertIsNone(self.followup(touch))  # the queued follow-up stopped with the reply


class SubjectTest(Base):
    def draft(self, touch, subject):
        person = self.db.execute("SELECT person_id, company_id FROM person WHERE person_id = "
                                 "(SELECT person_id FROM touch WHERE touch_id = ?)", (touch,)).fetchone()
        mid = self.followup(touch)["message_id"]
        d = DraftInput(message_id=mid, seq=1, subject=subject, body="Hi", hook="", role_kind="engineer",
                       person_name="P", person_email="p@acme.test", person_id=person["person_id"],
                       company_id=person["company_id"], mx="ok")
        return {c["code"]: c["severity"] for c in run_checks(self.db, d, banned=[("x", __import__("re").compile("zzz"))],
                                                             now=NOW)}

    def test_a_new_thread_follow_up_is_following_up_plus_the_first_subject(self):
        touch = self.resting()
        self.reopen()
        first = self.db.execute("SELECT subject FROM message WHERE touch_id = ? AND seq = 0", (touch,)).fetchone()[0]
        self.assertEqual(self.draft(touch, f"Following up: {first}")["followup_subject"], "pass")
        self.assertEqual(self.draft(touch, f"Re: {first}")["followup_subject"], "block")


if __name__ == "__main__":
    unittest.main()
