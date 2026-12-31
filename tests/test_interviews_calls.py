"""Calls Knock reads from his mail (Dec 21): what counts as a call, which company it is, his Keep and Not a call.
Scratch store, made-up companies, example addresses; never real mail."""
import unittest
from datetime import datetime, timezone

from outreach.interviews import calls
from outreach.interviews.records import read_records
from outreach.interviews.signals import detect, find_times, is_ats, own_words
from outreach.sending.mail import MessageMeta
from outreach.store import transaction
from tests import apiseed as s
from tests.hiretest import use_made_up_domains
from tests.storetest import fresh_store

NOW = "2026-12-21T18:00:00Z"
DEC19 = datetime(2026, 12, 19, 20, 0, tzinfo=timezone.utc)
CAL_SUBJECT = ("Appointment booked: Candidate Availability (Sam Doe) @ Mon Dec 28, 2026 11:30am - 11:50am (EST) "
               "(sam@school.example)")


def meta(subject, body="", sender="Pat <pat@fernvale.example>", *, at=DEC19, mid=None, thread="", headers=None,
         labels=("INBOX",)):
    meta.n = getattr(meta, "n", 0) + 1
    return MessageMeta(gmail_message_id=mid or f"m{meta.n}", thread_id=thread, from_addr=sender,
                       to_addr="sam@school.example", subject=subject, internal_ms=int(at.timestamp() * 1000),
                       labels=labels, headers=headers or {}, snippet=body)


def utc(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


class DetectTest(unittest.TestCase):
    def setUp(self):
        use_made_up_domains(self)

    def test_the_real_hiring_systems_are_on_the_list(self):
        for domain in ("applytojob.com", "us.greenhouse-mail.io", "hire.lever.co", "ashbyhq.com", "pfizer.myworkday.com",
                       "gem.com"):
            self.assertTrue(is_ats(domain), domain)
        self.assertFalse(is_ats("fernvale.example"))

    def test_a_hiring_systems_next_steps_counts_without_a_date(self):
        got = detect(meta("Fernvale - Product Engineer - Next Steps",
                          "Thanks for the video assessment. Please schedule a 20 minute conversation with our "
                          "coordinator.", "Fernvale <recruiting+12-ab@hire.example>"), own=False)
        self.assertEqual((got.kind, got.call, got.domain, got.hints),
                         ("ats_next_steps", None, "hire.example", ("Fernvale",)))

    def test_a_receipt_and_a_rejection_from_a_hiring_system_never_count(self):
        receipt = meta("Sam, we've received your application", "Thank you for your interest in Fernvale. If your "
                       "qualifications match our needs, we will contact you.", "Fernvale <noreply@hire.example>")
        no = meta("Fernvale - Engineer", "Thank you for interviewing. Unfortunately we will not be moving forward.",
                  "Fernvale <no-reply@mail.hire.example>")
        self.assertIsNone(detect(receipt, own=False))
        self.assertIsNone(detect(no, own=False))

    def test_receipts_that_mention_interviews_and_soft_rejections_never_count(self):
        ats = "Fernvale <no-reply@mail.hire.example>"
        for subject, body in [
            ("Thank you for applying to Fernvale", "Your application has been received. If your application seems "
             "like a good match we will contact you soon to schedule an interview."),
            ("Thank you for applying", "If selected, a member of our team will reach out to schedule a screening."),
            ("Fernvale Recruitment Update", "After a review, we have elected to pursue other qualified candidates."),
            ("Regarding your application", "We have filled the Engineer position and are no longer interviewing."),
            ("Thanks for your interest", "We are no longer hiring for this role, apply again for an interview."),
            ("Update", "The hiring team has decided to move forward in a different direction for this interview."),
            ("Thank you for applying to Fernvale!", "Your application has been received. If your experience aligns "
             "with the role, we will reach out with next steps. In the meantime, we invite you to read our blog."),
        ]:
            with self.subTest(subject):
                self.assertIsNone(detect(meta(subject, body, ats), own=False))
        moved_on = meta("Thank you for applying", "Thank you for applying! After looking at your background we would "
                        "like to move you forward to the first round interview.", ats)
        self.assertEqual(detect(moved_on, own=False).kind, "ats_next_steps")

    def test_a_booked_call_reads_its_time_and_length(self):
        got = detect(meta(CAL_SUBJECT, "Join with Google Meet", "Pat <pat@fernvale.example>"), own=False)
        self.assertEqual((got.kind, got.call.at, got.call.minutes), ("calendar_booked", utc("2026-12-28T16:30:00Z"), 20))
        self.assertTrue(got.named_hiring)

    def test_a_calendar_invite_and_the_body_form(self):
        got = detect(meta("Invitation: Intro @ Tue Dec 22, 2026 11am - 11:30am (CST) (sam@school.example)"),
                     own=False)
        self.assertEqual((got.kind, got.call.at, got.call.minutes), ("calendar_invite", utc("2026-12-22T17:00:00Z"), 30))
        body = "Monday Dec 28, 2026 ⋅ 11:30am \u2013 11:50am (Eastern Time - New York)"
        self.assertEqual([t.at for t in find_times(body, DEC19)], [utc("2026-12-28T16:30:00Z")])

    def test_his_reply_picking_one_slot_counts_and_the_quoted_offer_is_cut(self):
        body = ("Hi Lee, Tuesday, December 22 at 11:00 AM ET works. Google Meet is fine. Best, Sam "
                "From: lee@fernvale.example Sent: 21 December 2026 07:48 Here are some times: - Tuesday, December 22: "
                "10:00 AM, 10:30 AM - Wednesday, December 23 at 10:00 AM ET")
        got = detect(meta("Re: The role", body, "Sam <sam@school.example>", labels=("SENT",)), own=True)
        self.assertEqual((got.kind, got.call.at), ("slot_picked", utc("2026-12-22T16:00:00Z")))
        self.assertEqual(own_words(body).strip()[-9:], "Best, Sam")

    def test_his_reply_with_two_times_turning_one_down_or_not_a_reply_is_no_call(self):
        two = "Dec 22 at 11am ET or Dec 23 at 10am ET both work."
        down = "Dec 22 at 11am ET does not work for me, sorry."
        self.assertIsNone(detect(meta("Re: The role", two, labels=("SENT",)), own=True))
        self.assertIsNone(detect(meta("Re: The role", down, labels=("SENT",)), own=True))
        self.assertIsNone(detect(meta("Coffee", "Dec 22 at 11am ET works.", labels=("SENT",)), own=True))

    def test_a_person_writing_dates_is_not_a_call_signal(self):
        self.assertIsNone(detect(meta("Re: The role", "I'm free Tuesday, December 22 at 11:00 AM ET."), own=False))

    def test_a_weekday_that_does_not_fit_drops_the_date_and_a_past_date_rolls_to_next_year(self):
        self.assertEqual(find_times("Friday, December 22 at 11am", DEC19), [])
        self.assertEqual([t.at for t in find_times("Jan 5 at 3pm PT", DEC19)], [utc("2027-01-05T23:00:00Z")])


class MatchTest(unittest.TestCase):
    def setUp(self):
        use_made_up_domains(self)
        self.conn = fresh_store()

    def observe(self, m, *, own=False, touch_id=None, account_id=1):
        with transaction(self.conn):
            return calls.observe(self.conn, account_id, m, own=own, touch_id=touch_id, now=NOW)

    def ats(self, sender="Fernvale <recruiting+1-a@hire.example>", at=DEC19, body="Please schedule a call."):
        return meta("Fernvale - Engineer - Next Steps", body, sender, at=at)

    def test_the_hiring_systems_name_finds_the_company_and_proposes_an_application_first_call(self):
        fern = s.company(self.conn, "Fernvale")
        got = self.observe(self.ats())
        self.assertEqual((got.result, got.company, got.match.matched_by), ("new", "Fernvale", "ats"))
        row = self.conn.execute("SELECT company_id, status, channel, stage, call_at FROM interview_call").fetchone()
        self.assertEqual(tuple(row), (fern, "new", "application", "first_call", None))
        self.assertEqual(self.conn.execute("SELECT kind FROM event WHERE kind = 'call_found'").fetchone()[0],
                         "call_found")

    def test_two_companies_with_the_name_refuse_unless_one_holds_his_application(self):
        a = s.company(self.conn, "Fernvale")
        s.company(self.conn, "Fernvale", "backlog")
        self.conn.execute("INSERT INTO company_name_key(name_key, company_id, strong) SELECT 'fernvale', company_id, 1 "
                          "FROM company")
        got = self.observe(self.ats())
        self.assertEqual(got.result, "refused")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM interview_call").fetchone()[0], 0)
        s._insert(self.conn, "outreach_touch", {
            "company_id": a, "channel": "application", "sent_at": "2026-12-12T15:00:00Z", "created_at": NOW,
            "context": '{"source":"own","lane":"x","roleKind":"x","roleAgeDays":0,"rankerVersion":"x",'
                       '"signals":{},"roleNamed":false}'})
        got = self.observe(self.ats())
        self.assertEqual((got.result, got.match.company_id, got.match.matched_by), ("new", a, "application"))

    def test_a_booked_call_from_a_person_knock_holds_matches_by_domain_and_the_domain_named_twin_gives_way(self):
        named = s.company(self.conn, "Fernvale")
        twin = s.company(self.conn, "fernvale.example")
        self.conn.execute("INSERT INTO company_name_key(name_key, company_id, strong) VALUES ('fernvale', ?, 1), "
                          "('fernvaleexample', ?, 1)", (named, twin))
        s.person(self.conn, twin, email="pat@fernvale.example")
        got = self.observe(meta(CAL_SUBJECT, "Role you applied to: Engineer", "Pat <pat@fernvale.example>"))
        self.assertEqual((got.result, got.match.company_id, got.match.matched_by), ("new", named, "domain"))
        self.assertEqual(self.conn.execute("SELECT call_at, minutes FROM interview_call").fetchone()[:],
                         ("2026-12-28T16:30:00Z", 20))

    def test_free_mail_and_a_calendar_mail_naming_no_hiring_from_a_stranger_are_refused(self):
        s.company(self.conn, "Fernvale")
        self.assertEqual(self.observe(meta(CAL_SUBJECT, sender="Pat <pat@freemail.example>")).result, "refused")
        plain = meta("Invitation: Dinner @ Tue Dec 22, 2026 7pm - 9pm (EST)", sender="Pat <pat@fernvale.example>")
        got = self.observe(plain)
        self.assertEqual((got.result, got.match.matched_by),
                         ("refused", "a calendar mail that names no hiring, from nobody Knock holds"))

    def test_his_reply_in_their_thread_is_an_inbound_call_and_outside_a_thread_is_refused(self):
        co = s.company(self.conn, "Lumen")
        t = s.touch(self.conn, s.person(self.conn, co, email="lee@lumen.example"), "replied",
                    origin="import", reply_kind="unsorted", replied_at="2026-12-21T12:00:00Z",
                    first_sent_at="2026-12-19T20:00:00Z", first_rfc_id="<mine@school.example>",
                    gmail_thread_id="<theirs@lumen.example>")
        mine = meta("Re: The role", "Tuesday, December 22 at 11:00 AM ET works.", "Sam <sam@school.example>",
                    labels=("SENT",))
        got = self.observe(mine, own=True, touch_id=t)
        self.assertEqual((got.result, got.match.matched_by), ("new", "thread"))
        self.assertEqual(tuple(self.conn.execute("SELECT channel, stage, call_at FROM interview_call").fetchone()),
                         ("inbound", "first_call", "2026-12-22T16:00:00Z"))
        stray = meta("Re: Other", "Dec 23 at 10am ET works.", labels=("SENT",))
        self.assertEqual(self.observe(stray, own=True).result, "refused")

    def test_a_later_signal_updates_the_waiting_call_and_a_message_is_read_once(self):
        s.company(self.conn, "Fernvale")
        first = self.ats(at=datetime(2026, 12, 15, tzinfo=timezone.utc))
        self.assertEqual(self.observe(first).result, "new")
        self.assertEqual(self.observe(first).result, "seen")
        booked = meta(CAL_SUBJECT.replace("Candidate Availability", "Fernvale recruiter call"), "",
                      "Fernvale <scheduling@hire.example>")
        got = self.observe(booked)
        self.assertEqual(got.result, "updated")
        self.assertEqual(self.conn.execute("SELECT count(*), max(call_at), max(signal) FROM interview_call").fetchone()[:],
                         (1, "2026-12-28T16:30:00Z", "calendar_booked"))

    def test_a_call_already_kept_or_recorded_for_that_day_raises_nothing(self):
        fern = s.company(self.conn, "Fernvale")
        s._insert(self.conn, "interview_record", {"company_id": fern, "channel": "application", "stage": "first_call",
                                                  "source": "his file", "first_call_on": "2026-12-28",
                                                  "recorded_at": NOW})
        got = self.observe(meta(CAL_SUBJECT, "Role you applied to", "Fernvale <x@hire.example>"))
        self.assertEqual(got.result, "known")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM interview_call").fetchone()[0], 0)
        self.assertEqual(self.observe(self.ats()).result, "known")  # no date, while his first call is ahead

    def test_mail_from_before_his_record_was_written_is_covered_by_it(self):
        fern = s.company(self.conn, "Fernvale")
        s._insert(self.conn, "interview_record", {"company_id": fern, "channel": "inbound", "stage": "ghosted",
                                                  "source": "his file", "first_call_on": "2026-10-26",
                                                  "recorded_at": NOW})
        older = meta(CAL_SUBJECT, "Role you applied to", "Fernvale <x@hire.example>")  # sent Dec 19
        self.assertEqual(self.observe(older).result, "known")
        later = meta(CAL_SUBJECT, "Role you applied to", "Fernvale <x@hire.example>",
                     at=datetime(2026, 12, 22, tzinfo=timezone.utc))
        self.assertEqual(self.observe(later).result, "new")  # anything after his word is news

    def test_the_dry_run_writes_nothing(self):
        s.company(self.conn, "Fernvale")
        before = self.conn.total_changes
        got = calls.observe(self.conn, 1, self.ats(), own=False, touch_id=None, now=NOW, apply=False)
        self.assertEqual((got.result, self.conn.total_changes), ("new", before))


class ClickTest(unittest.TestCase):
    def setUp(self):
        use_made_up_domains(self)
        self.conn = fresh_store()
        self.fern = s.company(self.conn, "Fernvale")
        with transaction(self.conn):
            calls.observe(self.conn, 1, meta(CAL_SUBJECT, "Role you applied to", "Fernvale <x@hire.example>"),
                          own=False, touch_id=None, now=NOW)
        self.call = calls.pending(self.conn)[0]

    def test_keep_records_the_first_call_with_its_date(self):
        with transaction(self.conn):
            calls.keep(self.conn, self.call.call_id, self.call.revision, now=NOW)
        rec = read_records(self.conn)[self.fern]
        self.assertEqual((rec.channel, rec.stage, rec.first_call_on), ("application", "first_call", "2026-12-28"))
        self.assertEqual(calls.pending(self.conn), [])
        self.assertEqual([r.call_at for r in calls.kept_ahead(self.conn, NOW)], ["2026-12-28T16:30:00Z"])
        self.assertEqual(calls.next_dates(self.conn, NOW), {self.fern: ("2026-12-28", "2026-12-28T16:30:00Z")})
        kinds = [r[0] for r in self.conn.execute("SELECT kind FROM event WHERE company_id = ? ORDER BY event_id",
                                                 (self.fern,))]
        self.assertEqual(kinds[-1], "interview_recorded")

    def test_keep_on_a_company_with_a_record_moves_it_past_the_first_call(self):
        self.conn.execute("DELETE FROM interview_signal")
        self.conn.execute("DELETE FROM interview_call")
        s._insert(self.conn, "interview_record", {"company_id": self.fern, "channel": "inbound",
                                                  "stage": "first_call", "source": "his file",
                                                  "first_call_on": "2026-12-10",
                                                  "recorded_at": "2026-12-11T12:00:00Z"})
        with transaction(self.conn):
            got = calls.observe(self.conn, 1, meta(CAL_SUBJECT, "Interview", "Fernvale <x@hire.example>"),
                                own=False, touch_id=None, now=NOW)
        self.assertEqual(got.result, "new")
        call = calls.pending(self.conn)[0]
        self.assertEqual((call.stage, call.channel), ("past_first_call", "inbound"))
        with transaction(self.conn):
            calls.keep(self.conn, call.call_id, call.revision, now=NOW)
        rec = read_records(self.conn)[self.fern]
        self.assertEqual((rec.stage, rec.first_call_on, rec.revision), ("past_first_call", "2026-12-10", 2))

    def test_not_a_call_puts_it_away_and_a_stale_or_second_click_is_refused(self):
        with self.assertRaises(calls.CallError) as stale:
            calls.dismiss(self.conn, self.call.call_id, self.call.revision + 1, now=NOW)
        self.assertEqual(stale.exception.code, "conflict")
        with transaction(self.conn):
            calls.dismiss(self.conn, self.call.call_id, self.call.revision, now=NOW)
        self.assertEqual(read_records(self.conn), {})
        self.assertEqual(calls.pending(self.conn), [])
        with self.assertRaises(calls.CallError) as again:
            calls.keep(self.conn, self.call.call_id, self.call.revision + 1, now=NOW)
        self.assertEqual(again.exception.code, "conflict")
        with self.assertRaises(calls.CallError) as missing:
            calls.keep(self.conn, 999, 1, now=NOW)
        self.assertEqual(missing.exception.code, "not_found")

    def test_describe_time_reads_new_york_time(self):
        self.assertEqual(calls.describe_time("2026-12-28T16:30:00Z"), "Mon Dec 28 11:30am")
        self.assertEqual(calls.describe_time("2026-12-22T16:00:00Z"), "Tue Dec 22 11am")
        self.assertEqual(calls.describe_time(None), "no date in the mail")


if __name__ == "__main__":
    unittest.main()
