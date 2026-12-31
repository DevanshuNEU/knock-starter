"""Calls that get cancelled or moved (Dec 22): what counts as a cancel or a move, which call it changes, his Keep and Not
right. Scratch store, made-up companies, example addresses; never real mail."""
import unittest
from datetime import datetime, timezone

from outreach.interviews import calls, changes
from outreach.interviews.change_signals import detect_change
from outreach.interviews.records import read_records
from outreach.sending.mail import MessageMeta
from outreach.store import transaction
from tests import apiseed as s
from tests.hiretest import use_made_up_domains
from tests.storetest import fresh_store

NOW = "2026-12-22T06:00:00Z"  # Tue Dec 22, 1am in New York
LATE_NIGHT = datetime(2026, 12, 22, 5, 8, tzinfo=timezone.utc)  # Dec 22, 12:08am in New York
CANCEL_REPLY = ("Hi Sam, Thanks for getting back to me. I'd prefer to cancel today's call and keep your profile on "
                "file. Best, Lee On Mon, Dec 21, 2026 at 3:36 PM Sam wrote: Tuesday, December 22 at 11:00 AM ET works.")


def meta(subject, body="", sender="Lee <lee@brightwell.example>", *, at=LATE_NIGHT, thread="", labels=("INBOX",)):
    meta.n = getattr(meta, "n", 0) + 1
    return MessageMeta(gmail_message_id=f"c{meta.n}", thread_id=thread, from_addr=sender, to_addr="sam@school.example",
                       subject=subject, internal_ms=int(at.timestamp() * 1000), labels=labels, headers={},
                       snippet=body)


def utc(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


class DetectTest(unittest.TestCase):
    def setUp(self):
        use_made_up_domains(self)

    def test_their_reply_cancelling_the_call_counts_and_the_quoted_mail_is_cut(self):
        got = detect_change(meta("Re: Voice AI role", CANCEL_REPLY), own=False)
        self.assertEqual((got.kind, got.source, got.times), ("cancel", "their_reply", ()))

    def test_talk_of_cancelling_that_does_not_cancel_never_counts(self):
        for body in ("If you need to cancel the call, just let me know.",
                     "No need to cancel the call, see you then.",
                     "We won't cancel the interview over this.",
                     "Need to make changes to this event? Cancel or reschedule the meeting here.",
                     "Please cancel my subscription to the newsletter."):
            with self.subTest(body):
                self.assertIsNone(detect_change(meta("Re: Voice AI role", body), own=False))

    def test_calendar_cancels_read_the_time_they_cancel(self):
        google = detect_change(meta("Canceled event: Intro call @ Tue Dec 22, 2026 11am - 11:30am (EST) "
                                    "(sam@school.example)", sender="Lee <lee@brightwell.example>"), own=False)
        self.assertEqual((google.kind, google.source, [t.at for t in google.times]),
                         ("cancel", "calendar", [utc("2026-12-22T16:00:00Z")]))
        outlook = detect_change(meta("Canceled: Interview with Brightwell"), own=False)
        self.assertEqual((outlook.kind, outlook.source, outlook.times), ("cancel", "calendar", ()))
        booking = detect_change(meta("Canceled: 30 Minute Meeting between Lee and Sam", "Event Date/Time: 11:00am - "
                                     "Tuesday, December 22, 2026 (Eastern Time - US & Canada)",
                                     "Booking <no-reply@book.example>"), own=False)
        self.assertEqual((booking.kind, booking.source, [t.at for t in booking.times]),
                         ("cancel", "booking", [utc("2026-12-22T16:00:00Z")]))
        ats = detect_change(meta("Your interview with Brightwell has been cancelled", "", "Brightwell <x@hire.example>"),
                            own=False)
        self.assertEqual((ats.kind, ats.source), ("cancel", "booking"))

    def test_updates_and_reschedules_are_moves(self):
        upd = detect_change(meta("Updated invitation: Intro call @ Wed Dec 23, 2026 2pm - 2:30pm (EST)"), own=False)
        self.assertEqual((upd.kind, upd.source, [t.at for t in upd.times]),
                         ("move", "calendar", [utc("2026-12-23T19:00:00Z")]))
        theirs = detect_change(meta("Re: Voice AI role", "Something came up, can we reschedule our call to Wednesday, "
                                    "December 23 at 2:00 PM ET?"), own=False)
        self.assertEqual((theirs.kind, theirs.source, theirs.move_words), ("move", "their_reply", True))
        mine = detect_change(meta("Re: Voice AI role", "Could we do Wednesday, December 23 at 2:00 PM ET instead?",
                                  "Sam <sam@school.example>", labels=("SENT",)), own=True)
        self.assertEqual((mine.source, [t.at for t in mine.times]), ("his_reply", [utc("2026-12-23T19:00:00Z")]))

    def test_a_booking_or_an_invite_is_a_call_coming_not_a_change(self):
        self.assertIsNone(detect_change(meta("Invitation: Intro @ Tue Dec 22, 2026 11am - 11:30am (EST)",
                                             "Need to make changes? Cancel or reschedule the call."), own=False))
        self.assertIsNone(detect_change(meta("Coffee", "Dec 23 at 10am ET works.", labels=("SENT",)), own=True))


class ChangeCase(unittest.TestCase):
    def setUp(self):
        use_made_up_domains(self)
        self.conn = fresh_store()
        self.co = s.company(self.conn, "Brightwell")
        self.lee = s.person(self.conn, self.co, email="lee@brightwell.example")
        self.thread = s.touch(self.conn, self.lee, "replied", origin="import", reply_kind="interested",
                              replied_at="2026-12-21T12:00:00Z", first_sent_at="2026-12-19T20:00:00Z",
                              first_rfc_id="<mine@school.example>", gmail_thread_id="<mine@school.example>")

    def observe(self, m, *, own=False, touch_id=None, apply=True):
        with transaction(self.conn):
            return calls.observe(self.conn, 1, m, own=own, touch_id=touch_id, now=NOW, apply=apply)

    def record(self, first_call_on="2026-12-22", recorded_at="2026-12-22T04:13:52Z", company_id=None):
        s._insert(self.conn, "interview_record", {"company_id": company_id or self.co, "channel": "inbound",
                                                  "stage": "first_call", "source": "his file",
                                                  "first_call_on": first_call_on, "recorded_at": recorded_at})

    def kept_call(self, call_at, company_id=None):
        return s._insert(self.conn, "interview_call", {
            "company_id": company_id or self.co, "status": "kept", "call_at": call_at, "minutes": 20,
            "channel": "inbound", "stage": "first_call", "signal": "calendar_booked", "found_at": NOW,
            "decided_at": NOW})

    def count(self, table):
        return self.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


class CancelTest(ChangeCase):
    def test_the_live_miss_their_cancel_in_the_thread_clears_the_recorded_date_on_keep(self):
        self.record()
        got = self.observe(meta("Re: Voice AI role", CANCEL_REPLY), touch_id=self.thread)
        self.assertEqual((got.result, got.change_kind, got.old_on, got.match.matched_by),
                         ("new", "cancel", "2026-12-22", "thread"))
        [row] = changes.pending(self.conn)
        self.assertEqual((row.company, row.kind, row.old_on, row.new_at, row.signal),
                         ("Brightwell", "cancel", "2026-12-22", None, "their_reply"))
        self.assertEqual(read_records(self.conn)[self.co].first_call_on, "2026-12-22")  # nothing until his click
        with transaction(self.conn):
            changes.keep(self.conn, row.change_id, row.revision, now=NOW)
        self.assertIsNone(read_records(self.conn)[self.co].first_call_on)
        self.assertEqual((changes.pending(self.conn), calls.next_dates(self.conn, NOW)), ([], {}))
        text = self.conn.execute("SELECT json_extract(detail, '$.text') FROM event WHERE kind = 'call_cancelled'")
        self.assertEqual(text.fetchone()[0], "Call cancelled: Tue Dec 22")

    def test_a_kept_call_and_a_saved_answer_on_that_day_are_cleared_too(self):
        call = self.kept_call("2026-12-22T16:00:00Z")
        s._insert(self.conn, "interview_answer", {"folder": "brightwell", "answer": "yes", "company_id": self.co,
                                                  "next_on": "2026-12-22", "details_at": NOW, "answered_at": NOW})
        got = self.observe(meta("Canceled event: Intro call @ Tue Dec 22, 2026 11am - 11:30am (EST)"))
        self.assertEqual((got.result, got.match.matched_by), ("new", "domain"))
        row = changes.pending(self.conn)[0]
        self.assertEqual(row.old_at, "2026-12-22T16:00:00Z")
        with transaction(self.conn):
            changes.keep(self.conn, row.change_id, row.revision, now=NOW)
        self.assertIsNone(self.conn.execute("SELECT call_at FROM interview_call WHERE call_id = ?", (call,)).fetchone()[0])
        self.assertIsNone(self.conn.execute("SELECT next_on FROM interview_answer").fetchone()[0])
        self.assertEqual(calls.kept_ahead(self.conn, NOW), [])

    def test_a_booking_tool_cancel_naming_no_company_matches_the_one_kept_call_at_that_moment(self):
        self.kept_call("2026-12-22T16:00:00Z")
        cal = meta("Canceled: 30 Minute Meeting between Lee and Sam", "Event Date/Time: 11:00am - Tuesday, December "
                   "22, 2026 (Eastern Time - US & Canada)", "Booking <no-reply@book.example>")
        got = self.observe(cal)
        self.assertEqual((got.result, got.company, got.match.matched_by), ("new", "Brightwell", "time"))

    def test_two_kept_calls_at_that_moment_refuse(self):
        other = s.company(self.conn, "Northvale")
        self.kept_call("2026-12-22T16:00:00Z")
        self.kept_call("2026-12-22T16:00:00Z", company_id=other)
        cal = meta("Canceled: 30 Minute Meeting", "Event Date/Time: 11:00am - Tuesday, December 22, 2026",
                   "Booking <no-reply@book.example>")
        self.assertEqual(self.observe(cal).result, "refused")
        self.assertEqual(self.count("call_change"), 0)

    def test_wrong_matches_are_refused_and_write_nothing(self):
        self.record()
        cases = [
            ("a stranger's free mail", meta("Re: Lunch", "I have to cancel our call today.", "Al <al@freemail.example>")),
            ("a company with nothing ahead", meta("Re: Hi", "I have to cancel our call today.",
                                                  "Kim <kim@northvale.example>")),
            ("a calendar cancel for another day", meta("Canceled event: Intro call @ Wed Dec 30, 2026 11am - 11:30am "
                                                       "(EST)")),
            ("his reply outside any thread", meta("Re: Other", "Could we reschedule our call?",
                                                  "Sam <sam@school.example>", labels=("SENT",))),
        ]
        north = s.company(self.conn, "Northvale")
        s.person(self.conn, north, email="kim@northvale.example")
        for why, m in cases:
            with self.subTest(why):
                got = self.observe(m, own="SENT" in m.labels)
                self.assertIn(got.result, ("refused", "none"))
        self.assertEqual((self.count("call_change"), self.count("call_change_signal"), self.count("interview_call")),
                         (0, 0, 0))

    def test_two_dates_ahead_and_a_cancel_naming_neither_refuse(self):
        self.record(first_call_on="2026-12-22")
        self.kept_call("2026-12-29T16:00:00Z")
        got = self.observe(meta("Re: Voice AI role", CANCEL_REPLY), touch_id=self.thread)
        self.assertEqual((got.result, got.match.matched_by),
                         ("refused", "more than one call is ahead there and the mail names neither"))

    def test_mail_from_before_his_record_was_written_is_covered_by_it(self):
        self.record(recorded_at="2026-12-22T06:00:00Z")
        got = self.observe(meta("Re: Voice AI role", CANCEL_REPLY), touch_id=self.thread)
        self.assertEqual((got.result, self.count("call_change"), self.count("call_change_signal")), ("known", 0, 1))

    def test_the_dry_run_writes_nothing_and_a_message_is_read_once(self):
        self.record()
        m = meta("Re: Voice AI role", CANCEL_REPLY)
        before = self.conn.total_changes
        got = calls.observe(self.conn, 1, m, own=False, touch_id=self.thread, now=NOW, apply=False)
        self.assertEqual((got.result, self.conn.total_changes), ("new", before))
        self.assertEqual(self.observe(m, touch_id=self.thread).result, "new")
        self.assertEqual(self.observe(m, touch_id=self.thread).result, "seen")


class BackfillLineTest(ChangeCase):
    def test_the_dry_run_lists_the_cancel_in_plain_words_and_writes_nothing(self):
        from outreach.interviews import backfill
        self.record()
        before = self.conn.total_changes
        batch = backfill.Batch("sam@school.example", 1, (meta("Re: Voice AI role", CANCEL_REPLY),), False)
        report = backfill.run(self.conn, [batch], NOW, apply=False)
        lines = backfill.report_lines(report)
        self.assertEqual(self.conn.total_changes, before)
        self.assertTrue(any("call Tue Dec 22 cancelled, from their reply" in line for line in lines), lines)
        self.assertIn("Would raise 0 calls and 1 change to a call on Today", lines[-1])


class MoveTest(ChangeCase):
    def test_an_updated_invite_moves_the_kept_call_on_keep_and_the_next_date_follows(self):
        call = self.kept_call("2026-12-22T16:00:00Z")
        self.record()
        got = self.observe(meta("Updated invitation: Intro call @ Wed Dec 23, 2026 2pm - 2:30pm (EST)"))
        self.assertEqual((got.result, got.change_kind, got.new_at), ("new", "move", "2026-12-23T19:00:00Z"))
        row = changes.pending(self.conn)[0]
        with transaction(self.conn):
            changes.keep(self.conn, row.change_id, row.revision, now=NOW)
        self.assertEqual(tuple(self.conn.execute("SELECT call_at, minutes FROM interview_call WHERE call_id = ?",
                                                 (call,)).fetchone()), ("2026-12-23T19:00:00Z", 30))
        self.assertEqual(read_records(self.conn)[self.co].first_call_on, "2026-12-23")
        self.assertEqual(calls.next_dates(self.conn, NOW), {self.co: ("2026-12-23", "2026-12-23T19:00:00Z")})
        text = self.conn.execute("SELECT json_extract(detail, '$.text') FROM event WHERE kind = 'call_moved'")
        self.assertEqual(text.fetchone()[0], "Call moved: Tue Dec 22 to Wed Dec 23 2pm")

    def test_an_updated_invite_at_the_same_time_says_nothing_new(self):
        self.kept_call("2026-12-22T16:00:00Z")
        got = self.observe(meta("Updated invitation: Intro call @ Tue Dec 22, 2026 11am - 11:20am (EST)"))
        self.assertEqual((got.result, self.count("call_change")), ("known", 0))

    def test_an_updated_invite_with_nothing_held_is_read_as_a_call_coming_as_before(self):
        got = self.observe(meta("Updated invitation: Intro call @ Wed Dec 23, 2026 2pm - 2:30pm (EST)",
                                "Role you applied to"))
        self.assertEqual((got.result, got.change_kind, self.count("interview_call")), ("new", "", 1))

    def test_his_reply_proposing_a_new_time_moves_the_held_date(self):
        self.record()
        mine = meta("Re: Voice AI role", "Could we do Wednesday, December 23 at 2:00 PM ET instead?",
                    "Sam <sam@school.example>", labels=("SENT",))
        got = self.observe(mine, own=True, touch_id=self.thread)
        self.assertEqual((got.result, got.change_kind, got.new_at, self.count("interview_call")),
                         ("new", "move", "2026-12-23T19:00:00Z", 0))
        self.assertEqual(changes.pending(self.conn)[0].signal, "his_reply")

    def test_their_reschedule_with_no_single_time_clears_the_date_and_a_later_mail_updates_the_waiting_change(self):
        self.record()
        first = meta("Re: Voice AI role", "Something came up. Can we reschedule our call? Would Wednesday, December "
                     "23 at 2:00 PM ET or Thursday, December 24 at 10:00 AM ET work?")
        got = self.observe(first, touch_id=self.thread)
        self.assertEqual((got.result, got.change_kind, got.new_at), ("new", "move", None))
        mine = meta("Re: Voice AI role", "Wednesday, December 23 at 2:00 PM ET works.", "Sam <sam@school.example>",
                    at=datetime(2026, 12, 22, 5, 30, tzinfo=timezone.utc), labels=("SENT",))
        got = self.observe(mine, own=True, touch_id=self.thread)
        self.assertEqual((got.result, got.new_at), ("updated", "2026-12-23T19:00:00Z"))
        [row] = changes.pending(self.conn)
        self.assertEqual((row.new_at, row.signal, row.revision), ("2026-12-23T19:00:00Z", "his_reply", 2))

    def test_his_reply_with_nothing_held_still_picks_a_slot(self):
        mine = meta("Re: Voice AI role", "Tuesday, December 22 at 11:00 AM ET works.", "Sam <sam@school.example>",
                    labels=("SENT",))
        got = self.observe(mine, own=True, touch_id=self.thread)
        self.assertEqual((got.result, got.signal.kind), ("new", "slot_picked"))


class ClickTest(ChangeCase):
    def setUp(self):
        super().setUp()
        self.record()
        self.observe(meta("Re: Voice AI role", CANCEL_REPLY), touch_id=self.thread)
        self.row = changes.pending(self.conn)[0]

    def test_not_right_changes_nothing(self):
        with transaction(self.conn):
            changes.dismiss(self.conn, self.row.change_id, self.row.revision, now=NOW)
        self.assertEqual(read_records(self.conn)[self.co].first_call_on, "2026-12-22")
        self.assertEqual(changes.pending(self.conn), [])

    def test_a_stale_second_or_unknown_click_is_refused(self):
        with self.assertRaises(calls.CallError) as stale:
            changes.keep(self.conn, self.row.change_id, self.row.revision + 1, now=NOW)
        self.assertEqual(stale.exception.code, "conflict")
        with transaction(self.conn):
            changes.keep(self.conn, self.row.change_id, self.row.revision, now=NOW)
        with self.assertRaises(calls.CallError) as again:
            changes.dismiss(self.conn, self.row.change_id, self.row.revision + 1, now=NOW)
        self.assertEqual(again.exception.code, "conflict")
        with self.assertRaises(calls.CallError) as missing:
            changes.keep(self.conn, 999, 1, now=NOW)
        self.assertEqual(missing.exception.code, "not_found")

    def test_after_a_cancel_the_next_call_there_is_a_first_call_again(self):
        with transaction(self.conn):
            changes.keep(self.conn, self.row.change_id, self.row.revision, now=NOW)
        booked = meta("Appointment booked: Recruiter call @ Mon Dec 28, 2026 11:30am - 11:50am (EST)", "Interview",
                      at=datetime(2026, 12, 23, tzinfo=timezone.utc))
        got = self.observe(booked)
        self.assertEqual(got.result, "new")
        call = calls.pending(self.conn)[0]
        self.assertEqual(call.stage, "first_call")
        with transaction(self.conn):
            calls.keep(self.conn, call.call_id, call.revision, now=NOW)
        self.assertEqual(read_records(self.conn)[self.co].first_call_on, "2026-12-28")


if __name__ == "__main__":
    unittest.main()
