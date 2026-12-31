"""The faster pace (#9 pace ruling, 2026-12-28): from its first day a sender run waits for the next send moment and
runs again, instead of ending and leaving launchd to come back 2 minutes later, and the random breaks are shorter."""
import contextlib
import dataclasses
import io
import random
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from outreach.sending import __main__ as cli
from outreach.sending import accounts, claim, follow_on, human, queue, ramp
from outreach.sending.config import load_config
from outreach.sending.mail import Sent
from outreach.sending.tick import BUSY_LINE, TickReport
from tests import SHIPPED_SEND_CONFIG
from tests.sendtest import bounce, iso, prove, put_day, seed_email_person, seed_message, seed_sent, solo
from tests.storetest import fresh_store, seed_company

CFG = load_config(SHIPPED_SEND_CONFIG)
JAN4 = datetime(2027, 1, 4, 15, 0, tzinfo=timezone.utc)  # Monday, 10:00 in New York: the first day
JAN = CFG.on(date(2027, 1, 4))
GMAIL, School = (next(a.address for a in CFG.accounts if a.lane == lane) for lane in ("general", "sponsor"))


def RUN(wait_s, moment=None):
    return follow_on.NextRun(wait_s, moment)


class PaceDayTest(unittest.TestCase):
    def test_the_pace_changes_on_the_first_day_and_not_before(self):
        self.assertEqual(CFG.faster_from, date(2027, 1, 4))
        self.assertEqual(CFG.on(date(2027, 1, 3)), CFG)
        self.assertEqual((CFG.break_minutes, CFG.floor_jitter_minutes), ((10, 25), 0))
        self.assertEqual((JAN.break_minutes, JAN.floor_jitter_minutes), ((5, 10), 0.5))

    def test_nothing_else_changes_on_that_day(self):
        self.assertEqual(dataclasses.replace(JAN, break_minutes=CFG.break_minutes, floor_jitter_minutes=0,
                                             spread_gap_minutes=CFG.spread_gap_minutes), CFG)

    def test_two_minutes_stay_the_least_between_two_emails(self):
        """His dynamic pacing ruling (2026-11-17, #9): never under 2 minutes."""
        self.assertEqual(JAN.spread_gap_minutes, (2, 45))

    def test_gaps_stay_irregular_when_the_account_runs_behind(self):
        """Behind its limit every gap wants to be under the floor. A fixed floor would send every 2 minutes exactly."""
        rng = random.Random(5)
        behind = {"minutes_left": 60, "sends_left": 80, "day_minutes": 420, "limit": 175}
        gaps = [human.spread_gap(behind["minutes_left"], behind["sends_left"], rng, JAN, day_minutes=420, limit=175)
                for _ in range(2000)]
        low = JAN.spread_gap_minutes[0]
        self.assertGreaterEqual(min(gaps), low)
        short = [g for g in gaps if g < 5]
        self.assertLess(max(short), low + 0.5 + 1e-9)
        self.assertGreater(len({round(g, 2) for g in short}), 45, "spread over the half minute")
        breaks = [g for g in gaps if g >= 5]
        self.assertTrue(0.02 < len(breaks) / len(gaps) < 0.06, len(breaks))
        old = [human.spread_gap(60, 80, rng, CFG, day_minutes=420, limit=175) for _ in range(200)]
        self.assertIn(2, old, "before the first day the floor is as it was")

    def test_before_the_first_day_a_short_gap_draws_no_extra_random_number(self):
        """So the same seed gives this week's exact old gaps."""
        used, plain = random.Random(3), random.Random(3)
        human.spread_gap(60, 80, used, CFG, day_minutes=420, limit=175)
        plain.random(), plain.uniform(*CFG.spread_jitter)
        self.assertEqual(used.random(), plain.random())

    def test_the_expected_gap_follows_the_new_floor(self):
        self.assertEqual(human.expected_gap_minutes(60, 80, CFG), 2)
        self.assertEqual(human.expected_gap_minutes(60, 80, JAN), 2.25)
        self.assertEqual(human.expected_gap_minutes(420, 15, JAN), human.expected_gap_minutes(420, 15, CFG))


class NextRunTest(unittest.TestCase):
    """`follow_on.next_run`: how long this run waits before it runs again, or None to end it."""

    def setUp(self):
        self.db = fresh_store()
        self.addCleanup(self.db.close)
        self.db.execute("BEGIN")
        accounts.sync(self.db, CFG, iso(JAN4 - timedelta(days=1)))
        self.db.execute("COMMIT")
        self.db.execute("UPDATE sender_account SET auth_state = 'ok'")
        self.company = seed_company(self.db, "One")
        self.db.execute("INSERT INTO company_sender(company_id, account_id, pinned_at, pinned_by) SELECT ?, "
                        "account_id, ?, 'rule' FROM sender_account WHERE address = ?",
                        (self.company, iso(JAN4), GMAIL))

    def person(self, n, company=None):
        return seed_email_person(self.db, company or self.company, f"P {n}", f"p{n}@example.com")

    def spacing(self, at):
        self.db.execute("UPDATE sender_account SET next_send_at = ? WHERE address = ?", (iso(at), GMAIL))

    def next(self, now=JAN4, began=None, sent=True, cfg=JAN):
        return follow_on.next_run(self.db, cfg, now=now, began=began or now, sent=sent)

    def wait(self, **kwargs):
        found = self.next(**kwargs)
        return found.wait_s if found is not None else None

    def test_it_starts_reading_before_the_moment_and_holds_until_it(self):
        """The mail is read in the last seconds before the send, not after the moment has passed."""
        seed_message(self.db, self.person(1))
        self.spacing(JAN4 + timedelta(seconds=75))
        self.assertEqual(self.next(), follow_on.NextRun(75 - follow_on.LEAD_S, JAN4 + timedelta(seconds=75)))

    def test_a_moment_nearer_than_the_reads_starts_at_once_and_still_holds(self):
        seed_message(self.db, self.person(1))
        self.spacing(JAN4 + timedelta(seconds=8))
        self.assertEqual(self.next(), follow_on.NextRun(0, JAN4 + timedelta(seconds=8)))

    def test_before_the_first_day_the_run_ends(self):
        seed_message(self.db, self.person(1))
        early = datetime(2026, 12, 29, 15, 0, tzinfo=timezone.utc)
        self.spacing(early + timedelta(seconds=75))
        self.assertIsNone(self.wait(now=early))

    def test_it_never_waits_longer_than_launchd_would(self):
        """Replies are read, and a Send now click goes out, at least as often as before."""
        seed_message(self.db, self.person(1))
        self.spacing(JAN4 + timedelta(minutes=9))
        self.assertEqual(self.next(), follow_on.NextRun(120, None))

    def test_nothing_approved_ends_the_run(self):
        self.assertIsNone(self.wait())

    def test_a_moment_past_this_runs_end_ends_it(self):
        seed_message(self.db, self.person(1))
        self.spacing(JAN4 + timedelta(minutes=5))
        self.assertIsNone(self.wait(began=JAN4 - timedelta(minutes=CFG.faster_run_minutes - 4)))

    def test_a_moment_already_past_runs_again_at_once_after_a_send(self):
        seed_message(self.db, self.person(1))
        self.spacing(JAN4 - timedelta(seconds=5))
        self.assertEqual(self.wait(sent=True), 0)

    def test_an_email_the_run_could_not_send_ends_it(self):
        """Ready, but the run sent nothing: running again at once would only spin."""
        seed_message(self.db, self.person(1))
        self.spacing(JAN4 - timedelta(seconds=5))
        self.assertIsNone(self.wait(sent=False))

    def test_a_company_gap_waits_with_the_accounts_own_gap(self):
        """The company is free in 30 seconds and the account in 90: nothing can go before 90."""
        cfg = dataclasses.replace(JAN, per_company_gap_minutes=60, per_company_gap_jitter_minutes=0)
        seed_sent(self.db, self.person(1), at=JAN4 - timedelta(minutes=59, seconds=30))
        self.db.execute("UPDATE touch SET account_id = (SELECT account_id FROM sender_account WHERE address = ?)",
                        (GMAIL,))
        seed_message(self.db, self.person(2))
        self.spacing(JAN4 + timedelta(seconds=90))
        self.assertEqual(self.wait(cfg=cfg), 90 - follow_on.LEAD_S)

    def test_a_paused_sender_ends_the_run(self):
        seed_message(self.db, self.person(1))
        self.spacing(JAN4 + timedelta(seconds=75))
        self.db.execute("UPDATE sender SET paused = 1, pause_kind = 'by_you', paused_at = ? WHERE sender_id = 1",
                        (iso(JAN4),))
        self.assertIsNone(self.wait())

    def test_after_the_window_closes_the_run_ends(self):
        seed_message(self.db, self.person(1))
        late = datetime(2027, 1, 4, 22, 1, tzinfo=timezone.utc)  # 17:01 in New York
        self.spacing(late + timedelta(seconds=30))
        self.assertIsNone(self.wait(now=late))


    def test_due_soon_from_an_hour_before_the_window_until_it_closes_at_5pm(self):
        seed_message(self.db, self.person(1))
        self.assertTrue(follow_on.due_soon(self.db, JAN4, solo(CFG)))
        opens = datetime(2027, 1, 4, 13, 0, tzinfo=timezone.utc)
        self.assertTrue(follow_on.due_soon(self.db, opens - timedelta(minutes=59), solo(CFG)))
        self.assertFalse(follow_on.due_soon(self.db, opens - timedelta(hours=6), solo(CFG)), "never all night")
        last = datetime(2027, 1, 4, 21, 59, tzinfo=timezone.utc)  # 16:59 in New York
        self.assertTrue(follow_on.due_soon(self.db, last, solo(CFG)))
        self.assertFalse(follow_on.due_soon(self.db, last + timedelta(minutes=2), solo(CFG)))

    def test_due_soon_does_not_wait_for_the_faster_pace(self):
        """#9, 2026-12-29: the Mac stays awake in sending hours from now on; the faster pace still starts Jan 4."""
        dec30 = datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc)
        seed_message(self.db, self.person(1))
        self.assertTrue(follow_on.due_soon(self.db, dec30, solo(CFG)))
        self.spacing(dec30 + timedelta(seconds=60))
        self.assertIsNone(self.wait(now=dec30))

    def test_due_soon_is_false_with_nothing_approved(self):
        self.assertFalse(follow_on.due_soon(self.db, JAN4, solo(CFG)))


class RunLoopTest(unittest.TestCase):
    """`_run`: one full tick after another, each on its own connection, with the wait in between."""

    def setUp(self):
        self.now = JAN4
        self.waits = []
        self.reports = []
        self.ticks = []
        self.held = []
        self.opened = []

        def tick(conn, deps, cfg, *, dry_run=False):
            self.ticks.append((self.now, conn))
            self.now += timedelta(seconds=10)
            deps.hold()
            self.held.append(self.now)
            self.now += timedelta(seconds=20)
            return self.reports.pop(0)

        def connect(**kwargs):
            conn = mock.MagicMock(name="conn")
            conn.execute.return_value.fetchone.return_value = {"status": self.status}
            self.opened.append(conn)
            return conn

        self.status = "ok"
        for patch in (mock.patch.object(cli, "run_tick", tick), mock.patch.object(cli, "connect", connect),
                      mock.patch.object(cli, "_clients", return_value={}),
                      mock.patch.object(cli, "load_banned", return_value=((), None)),
                      mock.patch.object(cli, "launchctl_loaded", return_value=lambda: False)):
            patch.start()
            self.addCleanup(patch.stop)
        self.awake = mock.patch.object(cli, "_stay_awake").start()
        self.wait_for = mock.patch.object(cli.follow_on, "next_run").start()
        self.more = mock.patch.object(cli.follow_on, "due_soon", return_value=False).start()
        self.addCleanup(mock.patch.stopall)

    def report(self, *sent, lines=(), auth="ok"):
        self.reports.append(TickReport(auth=auth, day=None, reconciled={}, inbound={}, sent=sent, would_send=None,
                                       waiting={}, dry_run=False, lines=lines))

    def sleep(self, seconds):
        self.waits.append(seconds)
        self.now += timedelta(seconds=seconds)

    def go(self, dry_run=False):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = cli._run(dry_run, clock=lambda: self.now, sleep=self.sleep)
        self.out = out.getvalue()
        return code

    def test_it_runs_again_at_the_moment_until_nothing_is_due(self):
        self.report(1), self.report(2), self.report()
        self.wait_for.side_effect = [RUN(75), RUN(40), None]
        self.assertEqual(self.go(), 0)
        self.assertEqual(self.waits, [75, 40])
        self.assertEqual(len(self.ticks), 3)
        self.assertEqual(self.ticks[1][0], JAN4 + timedelta(seconds=105))
        self.assertEqual(self.out.count("tick: auth ok"), 3)

    def test_the_tick_holds_after_its_reads_until_the_moment(self):
        self.report(1), self.report()
        moment = JAN4 + timedelta(seconds=75)  # the first tick ends at 30, waits 25, reads to 65, holds 10
        self.wait_for.side_effect = [RUN(25, moment), None]
        self.go()
        self.assertEqual(self.waits, [25, 10])
        self.assertEqual(self.held[1], moment)

    def test_reads_that_end_after_the_moment_hold_nothing(self):
        self.report(1), self.report()
        self.wait_for.side_effect = [RUN(25, JAN4 + timedelta(seconds=60)), None]
        self.go()
        self.assertEqual(self.waits, [25])

    def test_every_run_has_its_own_connection_closed_before_the_wait(self):
        self.report(1), self.report()
        self.wait_for.side_effect = [RUN(75), None]
        closed = []
        self.sleep = lambda seconds: closed.append(self.opened[0].close.called)
        self.go()
        self.assertEqual(closed, [True])
        self.assertEqual(len(self.opened), 2)

    def test_the_wait_is_judged_from_when_the_run_began(self):
        self.report(1), self.report()
        self.wait_for.side_effect = [RUN(75), None]
        self.go()
        self.assertEqual([c.kwargs["began"] for c in self.wait_for.call_args_list], [JAN4, JAN4])
        self.assertEqual([c.kwargs["sent"] for c in self.wait_for.call_args_list], [True, False])

    def test_a_partial_tick_ends_the_run(self):
        """Mail not fully read, a send in doubt, a locked store: the next one comes from launchd, as before."""
        self.status = "partial"
        self.report(1)
        self.assertEqual(self.go(), 1)
        self.wait_for.assert_not_called()
        self.assertEqual(self.waits, [])

    def test_another_tick_running_ends_the_run(self):
        self.report(lines=(BUSY_LINE,), auth="skipped")
        self.assertEqual(self.go(), 0)
        self.wait_for.assert_not_called()

    def test_a_dry_run_is_one_tick(self):
        self.report()
        self.go(dry_run=True)
        self.wait_for.assert_not_called()
        self.assertEqual(len(self.ticks), 1)

    def test_the_mac_stays_awake_only_once_it_waits(self):
        self.report()
        self.wait_for.side_effect = [None]
        self.go()
        self.awake.assert_not_called()
        self.report(1), self.report(2), self.report()
        self.wait_for.side_effect = [RUN(75), RUN(40), None]
        self.go()
        self.awake.assert_called_once_with()

    def test_the_mac_stays_awake_until_launchd_starts_the_next_run_while_emails_are_due_today(self):
        """On battery it sleeps after a minute, and the next run starts 2 minutes after this one ends."""
        self.more.return_value = True
        self.report(1)
        self.wait_for.side_effect = [None]
        self.go()
        self.awake.assert_called_once_with(cli.BRIDGE_S)
        self.assertGreater(cli.BRIDGE_S, follow_on.MAX_WAIT_S)
        self.awake.reset_mock()
        self.status = "partial"  # a run that ended early still has emails due
        self.report(1)
        self.go()
        self.awake.assert_called_once_with(cli.BRIDGE_S)
        self.awake.reset_mock()
        self.report()
        self.go(dry_run=True)
        self.awake.assert_not_called()

    def test_an_error_working_out_the_wait_ends_the_run_quietly(self):
        import sqlite3
        self.report(1)
        self.wait_for.side_effect = sqlite3.OperationalError("database is locked")
        self.assertEqual(self.go(), 0)
        self.assertEqual(self.waits, [])


class MostADayTest(unittest.TestCase):
    """Example University's 175 a day (#9, 2026-12-28): climbed to by the ramp's own step, and never passed."""

    def setUp(self):
        self.db = fresh_store()
        self.addCleanup(self.db.close)
        self.db.execute("BEGIN")
        self.rows = accounts.sync(self.db, CFG, iso(JAN4 - timedelta(days=9)))
        self.db.execute("COMMIT")
        self.db.execute("UPDATE sender_account SET auth_state = 'ok'")
        self.rows = accounts.in_play(self.db, CFG)
        self.school = self.rows[School]
        self.company = seed_company(self.db, "Sponsor")
        self.n = 0

    def pin(self, company):
        self.db.execute("INSERT INTO company_sender(company_id, account_id, pinned_at, pinned_by) VALUES (?, ?, ?, 'rule')",
                        (company, self.school.account_id, iso(JAN4)))

    def day(self, day, limit, outcome="clean"):
        put_day(self.db, day, limit, outcome=outcome, account_id=self.school.account_id)

    def limit(self, day):
        return ramp.effective_limit(self.db, self.school, day, CFG)

    def test_the_limit_holds_at_150_this_week_and_climbs_from_the_first_day(self):
        self.day("2026-12-29", 150)
        self.assertEqual(self.limit(date(2026, 12, 30)), 150)
        self.day("2026-12-30", 150)
        self.assertEqual(self.limit(date(2027, 1, 4)), 160)
        self.day("2027-01-04", 160)
        self.assertEqual(self.limit(date(2027, 1, 5)), 170)
        self.day("2027-01-05", 170)
        self.assertEqual(self.limit(date(2027, 1, 6)), 175)
        self.day("2027-01-06", 175)
        self.assertEqual(self.limit(date(2027, 1, 7)), 175)

    def test_gmail_keeps_its_ceiling(self):
        gmail = self.rows[GMAIL]
        put_day(self.db, "2027-01-04", 40, outcome="clean", account_id=gmail.account_id)
        self.assertEqual(ramp.effective_limit(self.db, gmail, date(2027, 1, 5), CFG), 40)

    def sent(self, n, bounced=0, now=JAN4):
        """`n` emails out this morning, `bounced` of them bounced."""
        for i in range(n):
            self.n += 1
            person = seed_email_person(self.db, seed_company(self.db, f"C{self.n}"), f"S {self.n}", f"s{self.n}@x.co")
            seed_sent(self.db, person, at=now - timedelta(minutes=90, seconds=i), account_id=self.school.account_id)
            if i < bounced:
                touch = self.db.execute("SELECT touch_id FROM touch WHERE person_id = ?", (person,)).fetchone()[0]
                bounce(self.db, touch, now - timedelta(minutes=80))

    def waiting(self, urgent, now=JAN4):
        self.pin(self.company)
        person = seed_email_person(self.db, self.company, "W", "w@x.test")
        mid = seed_message(self.db, person)
        if urgent:
            self.db.execute("UPDATE message SET priority = 'now', urgent_at = ? WHERE message_id = ?", (iso(now), mid))
        return next(v for v in queue.verdicts(self.db, now, CFG, self.rows, day=None, gate=None)
                    if v.message_id == mid)

    def test_nothing_goes_past_175(self):
        put_day(self.db, "2027-01-04", 175, account_id=self.school.account_id)
        self.sent(175)
        self.assertEqual(self.waiting(urgent=False).reason, "daily_limit")

    def test_send_now_cannot_pass_175_and_says_so(self):
        put_day(self.db, "2027-01-04", 175, account_id=self.school.account_id)
        self.sent(175)
        verdict = self.waiting(urgent=True)
        self.assertEqual((verdict.reason, verdict.text), ("daily_limit", queue.URGENT_MOST_TEXT))

    def test_send_now_may_still_pass_a_lower_limit(self):
        put_day(self.db, "2027-01-04", 160, account_id=self.school.account_id)
        self.sent(160)
        self.assertEqual(self.waiting(urgent=True).reason, "ready")

    def test_a_bounced_email_counts_in_the_175(self):
        put_day(self.db, "2027-01-04", 175, account_id=self.school.account_id)
        self.sent(175, bounced=2)
        self.assertEqual(self.waiting(urgent=False).reason, "daily_limit")

    def test_before_the_first_day_a_bounced_email_leaves_its_slot(self):
        early = datetime(2026, 12, 29, 15, 0, tzinfo=timezone.utc)
        put_day(self.db, "2026-12-29", 15, account_id=self.school.account_id)
        self.sent(15, bounced=2, now=early)
        self.assertEqual(self.waiting(urgent=False, now=early).reason, "ready")


class GapStartTest(unittest.TestCase):
    """From the first day a gap counts from the moment the email was handed over, not from when Sent Items showed it."""

    def gap_after(self, start):
        db = fresh_store()
        self.addCleanup(db.close)
        db.execute("PRAGMA fullfsync = ON")
        cfg = dataclasses.replace(solo(CFG), break_chance=1e-9, spread_jitter=(1.0, 1.0))
        accounts.sync(db, cfg, iso(start - timedelta(days=1)))
        prove(db)
        mid = seed_message(db, seed_email_person(db, seed_company(db, "A"), "A", "a@x.test"))
        now = [start]

        class Slow:
            def send(self, outgoing):
                now[0] += timedelta(seconds=20)
                return Sent("g1", "t1", "<r1@x>", outgoing.marker)

        account = accounts.in_play(db, cfg)[cfg.accounts[0].address]
        queued = next(q for q in queue.load_queue(db, cfg) if q.message_id == mid)
        self.assertEqual(claim.send_one(db, Slow(), queued, cfg, now=iso(start), clock=lambda: now[0],
                                        rng=random.Random(1), account=account), "sent")
        at, sent_at = db.execute("SELECT next_send_at, (SELECT sent_at FROM message WHERE message_id = ?) FROM "
                                 "sender_account WHERE account_id = 1", (mid,)).fetchone()
        self.assertEqual(sent_at, iso(start + timedelta(seconds=20)), "the send itself is recorded as before")
        gap = human.expected_gap_minutes(420, 14, cfg)  # 10:00 to 17:00
        return (datetime.fromisoformat(at) - start).total_seconds(), gap * 60

    def test_the_gap_counts_from_the_hand_over(self):
        got, gap = self.gap_after(JAN4)
        self.assertAlmostEqual(got, gap, delta=2)

    def test_before_the_first_day_it_counts_from_sent_items(self):
        got, gap = self.gap_after(datetime(2026, 12, 29, 15, 0, tzinfo=timezone.utc))
        self.assertAlmostEqual(got, gap + 20, delta=3)


class StayAwakeTest(unittest.TestCase):
    def test_it_holds_off_idle_sleep_while_this_process_lives(self):
        with mock.patch.object(cli.subprocess, "Popen") as popen, mock.patch.object(cli.os, "getpid", return_value=42):
            cli._stay_awake()
            cli._stay_awake(180)
        self.assertEqual([c.args[0] for c in popen.call_args_list],
                         [["/usr/bin/caffeinate", "-i", "-w", "42"], ["/usr/bin/caffeinate", "-i", "-t", "180"]])

    def test_a_mac_without_it_sends_anyway(self):
        with mock.patch.object(cli.subprocess, "Popen", side_effect=OSError("no")), \
                contextlib.redirect_stderr(io.StringIO()):
            cli._stay_awake()


if __name__ == "__main__":
    unittest.main()
