"""His own sent mail (#351): what each email he sent himself is tied to, and when a reply he answered stops waiting.

Each test builds MessageMeta the way the clients read them: a Gmail message with its thread id, a Mail.app one named
`mailapp:<Message-ID>` whose thread is the first Message-ID of its References. Addresses are fictional."""
import unittest
from datetime import datetime, timedelta, timezone

from outreach.api.queries.replies import replies_waiting
from outreach.sending import accounts, own_mail
from outreach.sending.config import load_config
from outreach.sending.mail import MessageMeta
from tests.sendtest import iso, seed_email_person, seed_sent
from tests.storetest import fresh_store, seed_company

UTC = timezone.utc
CFG = load_config()
GMAIL, School = CFG.accounts[1], CFG.accounts[2]
T0 = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)


def meta(gid: str, to: str, subject: str, at: datetime, *, thread: str = "", headers: dict | None = None,
         from_addr: str = GMAIL.address) -> MessageMeta:
    return MessageMeta(gmail_message_id=gid, thread_id=thread, from_addr=from_addr, to_addr=to, subject=subject,
                       internal_ms=int(at.timestamp() * 1000), labels=("SENT",), headers=dict(headers or {}),
                       snippet="")


class Base(unittest.TestCase):
    def setUp(self):
        self.db = fresh_store()
        self.rows = accounts.sync(self.db, CFG, iso(T0))
        self.gmail_id = self.rows[GMAIL.address].account_id
        self.neu_id = self.rows[School.address].account_id
        self.n = 0

    def thread(self, company: str = "Acme", *, account_id: int | None = None, thread: str | None = None,
               rfc: str | None = None, email: str | None = None) -> tuple[int, int, int]:
        """A person Knock emailed on Dec 1: (company id, person id, touch id)."""
        self.n += 1
        cid = seed_company(self.db, company)
        email = email or f"lead{self.n}@{company.lower()}.example"
        pid = seed_email_person(self.db, cid, f"Lead {self.n}", email)
        seed_sent(self.db, pid, at=T0, thread=thread, rfc=rfc, account_id=account_id or self.gmail_id)
        touch = self.db.execute("SELECT touch_id FROM touch WHERE person_id = ?", (pid,)).fetchone()[0]
        return cid, pid, touch

    def reply(self, touch_id: int, at: datetime, gid: str | None = None) -> None:
        """Their reply at `at`: stored as inbound mail, the touch replied and unsorted, the company held."""
        self.n += 1
        when = iso(at)
        self.db.execute(
            "INSERT INTO inbound_message(touch_id, gmail_message_id, from_addr, kind, received_at, recorded_at) "
            "VALUES (?, ?, 'lead@acme.example', 'human', ?, ?)", (touch_id, gid or f"in-{self.n}", when, when))
        self.db.execute("UPDATE touch SET state = 'replied', replied_at = coalesce(replied_at, ?), "
                        "reply_kind = coalesce(reply_kind, 'unsorted') WHERE touch_id = ?", (when, touch_id))

    def record(self, account_id: int, m: MessageMeta) -> str:
        found = own_mail.match_own(self.db, account_id, m)
        return own_mail.record_own(self.db, account_id, m, found, iso(T0 + timedelta(days=3)))

    def touch(self, touch_id: int):
        return self.db.execute("SELECT * FROM touch WHERE touch_id = ?", (touch_id,)).fetchone()

    def own_rows(self):
        return self.db.execute("SELECT * FROM own_sent ORDER BY own_id").fetchall()

    def waiting(self) -> list[int]:
        return [r.touch_id for r in replies_waiting(self.db)]


class MatchTest(Base):
    def test_answer_in_thread_marks_answered(self):
        # The school account: Knock's first email's Message-ID names the thread, and his reply's References carry it.
        first = "<first1@example.example>"
        _, _, touch = self.thread(account_id=self.neu_id, thread=first, rfc=first)
        self.reply(touch, T0 + timedelta(days=1), gid="mailapp:<r1@acme.example>")
        self.assertEqual(self.waiting(), [touch])
        mine = meta("mailapp:<mine1@example.example>", "lead1@acme.example", "Re: Hello", T0 + timedelta(days=2),
                    thread=first, headers={"in-reply-to": "<r1@acme.example>", "references": f"{first} <r1@acme.example>"},
                    from_addr=School.address)
        found = own_mail.match_own(self.db, self.neu_id, mine)
        self.assertEqual((found.touch_id, found.match), (touch, "thread"))
        self.assertEqual(self.record(self.neu_id, mine), "answered")
        self.assertEqual(self.touch(touch)["answered_at"], iso(T0 + timedelta(days=2)))
        self.assertEqual(self.waiting(), [])
        [row] = self.own_rows()
        self.assertEqual((row["status"], row["match"], row["touch_id"]), ("answered", "thread", touch))
        event = self.db.execute("SELECT * FROM event WHERE kind = 'answered'").fetchone()
        self.assertEqual((event["entity"], event["entity_id"], event["actor"]), ("touch", touch, "sender"))

    def test_answer_by_headers_marks_answered(self):
        # Gmail filed his reply in a thread of its own; its References still name Knock's email.
        _, _, touch = self.thread(rfc="<knock2@mail.gmail.com>", thread="t-knock")
        self.reply(touch, T0 + timedelta(days=1))
        mine = meta("g-mine", "lead1@acme.example", "Re: Hello", T0 + timedelta(days=2), thread="t-other",
                    headers={"references": "<knock2@mail.gmail.com> <r9@acme.example>",
                             "in-reply-to": "<r9@acme.example>"})
        self.assertEqual(own_mail.match_own(self.db, self.gmail_id, mine).match, "headers")
        self.assertEqual(self.record(self.gmail_id, mine), "answered")
        self.assertEqual(self.waiting(), [])

    def test_in_reply_to_a_stored_reply_matches(self):
        # The school account stores a reply under `mailapp:<its Message-ID>`, so his answer naming it matches.
        _, _, touch = self.thread(account_id=self.neu_id, thread="<f3@example.example>",
                                  rfc="<f3@example.example>")
        self.reply(touch, T0 + timedelta(days=1), gid="mailapp:<r3@acme.example>")
        mine = meta("mailapp:<m3@example.example>", "someone@acme.example", "Re: Hello", T0 + timedelta(days=2),
                    thread="<r3@acme.example>", headers={"in-reply-to": "<r3@acme.example>"}, from_addr=School.address)
        self.assertEqual(own_mail.match_own(self.db, self.neu_id, mine).match, "in_reply_to")
        self.assertEqual(self.record(self.neu_id, mine), "answered")

    def test_knock_own_send_is_not_his_mail(self):
        _, _, touch = self.thread()
        marked = meta("g-knock", "lead1@acme.example", "Hello 1", T0, thread="t1",
                      headers={"x-outreach-id": "<claim@knock.local>"})
        self.assertTrue(own_mail.match_own(self.db, self.gmail_id, marked).knock)
        self.assertEqual(self.record(self.gmail_id, marked), "knock")
        # The school account cannot carry the marker: a send whose copy was not found yet (no id stored) is Knock's
        # by the same address and subject.
        _, _, school = self.thread("Beta", account_id=self.neu_id, thread="<f4@example.example>",
                                   rfc="<f4@example.example>")
        self.db.execute("UPDATE message SET gmail_message_id = NULL WHERE touch_id = ?",
                        (school,))
        subject = self.db.execute("SELECT subject FROM message WHERE touch_id = ?", (school,)).fetchone()[0]
        copy = meta("mailapp:<f4@example.example>", "lead2@beta.example", subject, T0,
                    thread="<f4@example.example>", from_addr=School.address)
        self.assertEqual(self.record(self.neu_id, copy), "knock")
        # A school send already found in Sent Items is Knock's by the id it was stored under.
        _, _, found = self.thread("Gamma", account_id=self.neu_id, thread="<f5@example.example>",
                                  rfc="<f5@example.example>")
        self.db.execute("UPDATE message SET gmail_message_id = 'mailapp:<f5@example.example>' WHERE touch_id = ?",
                        (found,))
        subject = self.db.execute("SELECT subject FROM message WHERE touch_id = ?", (found,)).fetchone()[0]
        copy = meta("mailapp:<f5@example.example>", "lead3@gamma.example", subject, T0,
                    thread="<f5@example.example>", from_addr=School.address)
        self.assertEqual(self.record(self.neu_id, copy), "knock")
        self.assertEqual(self.own_rows(), [])

    def test_his_answer_to_someone_he_added_by_hand_is_his_mail(self):
        # Dec 21: he added a recruiter from his own sent mail (`own_people`), which stores his first email as an
        # imported `sent` message with no id. His later answer in that thread keeps the same subject and address; it
        # was taken for Knock's own send and never stored, so the reply kept waiting.
        cid = seed_company(self.db, "Clinic")
        pid = seed_email_person(self.db, cid, "Recruiter", "recruiter@clinic.example")
        first = "<hand1@example.example>"
        subject = "Re: Full-stack engineer role"
        touch = self.db.execute(
            "INSERT INTO touch(person_id, origin, state, gmail_thread_id, first_rfc_id, first_sent_at, account_id, "
            "created_at, updated_at) VALUES (?, 'import', 'open', ?, ?, ?, ?, ?, ?)",
            (pid, "<theirs@clinic.example>", first, iso(T0), self.neu_id, iso(T0), iso(T0))).lastrowid
        self.db.execute(
            "INSERT INTO message(touch_id, seq, state, subject, body, saved_by, rfc_message_id, sent_at, created_at, "
            "updated_at) VALUES (?, 0, 'sent', ?, 'hand', 'owner', ?, ?, ?, ?)",
            (touch, subject, first, iso(T0), iso(T0), iso(T0)))
        self.reply(touch, T0 + timedelta(days=1), gid="mailapp:<r7@clinic.example>")
        self.assertEqual(self.waiting(), [touch])
        mine = meta("mailapp:<hand2@example.example>", "recruiter@clinic.example", subject,
                    T0 + timedelta(days=1, hours=8), thread="<theirs@clinic.example>",
                    headers={"in-reply-to": "<r7@clinic.example>"}, from_addr=School.address)
        self.assertFalse(own_mail.match_own(self.db, self.neu_id, mine).knock)
        self.assertEqual(self.record(self.neu_id, mine), "answered")
        self.assertEqual(self.waiting(), [])
        [row] = self.own_rows()
        self.assertEqual((row["status"], row["touch_id"]), ("answered", touch))

    def test_his_answer_with_the_subject_of_knocks_follow_up_is_his_mail(self):
        # Knock's follow-up on the school account is "Re: <first subject>", and so is his own answer to their reply.
        # Knock's send is known by the id it was stored under, so his answer is never taken for it.
        first = "<f6@example.example>"
        _, pid, touch = self.thread("Delta", account_id=self.neu_id, thread=first, rfc=first)
        self.db.execute("UPDATE message SET gmail_message_id = ? WHERE touch_id = ?", (f"mailapp:{first}", touch))
        follow = seed_sent(self.db, pid, at=T0 + timedelta(days=3), seq=1, rfc="<f6b@example.example>")
        self.db.execute("UPDATE message SET gmail_message_id = ? WHERE message_id = ?",
                        ("mailapp:<f6b@example.example>", follow))
        subject = self.db.execute("SELECT subject FROM message WHERE message_id = ?", (follow,)).fetchone()[0]
        self.reply(touch, T0 + timedelta(days=4), gid="mailapp:<r8@delta.example>")
        mine = meta("mailapp:<mine6@example.example>", "lead1@delta.example", subject,
                    T0 + timedelta(days=5), thread=first, from_addr=School.address,
                    headers={"in-reply-to": "<r8@delta.example>", "references": f"{first} <r8@delta.example>"})
        self.assertFalse(own_mail.match_own(self.db, self.neu_id, mine).knock)
        self.assertEqual(self.record(self.neu_id, mine), "answered")
        self.assertEqual(self.waiting(), [])

    def test_hand_mail_to_known_person_is_known_person(self):
        _, person, touch = self.thread()
        mine = meta("g-k", "Lead One <lead1@acme.example>", "Quick question", T0 + timedelta(days=1), thread="t-new")
        found = own_mail.match_own(self.db, self.gmail_id, mine)
        self.assertEqual((found.person_id, found.touch_id, found.match), (person, touch, "address"))
        self.assertEqual(self.record(self.gmail_id, mine), "known_person")
        self.assertIsNone(self.touch(touch)["answered_at"])

    def test_hand_mail_to_stranger_is_unknown(self):
        mine = meta("g-u", "someone@nowhere.example", "Hi", T0, thread="t-u")
        found = own_mail.match_own(self.db, self.gmail_id, mine)
        self.assertEqual((found.person_id, found.touch_id, found.match), (None, None, "none"))
        self.assertEqual(self.record(self.gmail_id, mine), "unknown")
        [row] = self.own_rows()
        self.assertEqual((row["to_addr"], row["status"]), ("someone@nowhere.example", "unknown"))

    def test_an_email_to_two_known_people_is_ambiguous(self):
        self.thread("Acme", email="one@acme.example")
        self.thread("Beta", email="two@beta.example")
        found = own_mail.match_own(self.db, self.gmail_id,
                                   meta("g-a", "one@acme.example, Two <two@beta.example>", "Hi", T0))
        self.assertTrue(found.ambiguous)
        self.assertEqual((found.person_id, found.match), (None, "none"))

    def test_mail_before_their_reply_is_no_answer(self):
        _, _, touch = self.thread(thread="t5")
        self.reply(touch, T0 + timedelta(days=2))
        early = meta("g-early", "lead1@acme.example", "Re: Hello", T0 + timedelta(days=1), thread="t5")
        self.assertEqual(self.record(self.gmail_id, early), "known_person")
        self.assertEqual(self.waiting(), [touch])

    def test_recording_twice_writes_once(self):
        _, _, touch = self.thread(thread="t6")
        self.reply(touch, T0 + timedelta(days=1))
        mine = meta("g-6", "lead1@acme.example", "Re: Hello", T0 + timedelta(days=2), thread="t6")
        self.assertEqual(self.record(self.gmail_id, mine), "answered")
        changes = self.db.total_changes
        self.assertEqual(self.record(self.gmail_id, mine), "answered")
        self.assertEqual(self.db.total_changes, changes)
        self.assertEqual(len(self.own_rows()), 1)


class WaitingTest(Base):
    def test_new_reply_after_his_answer_waits_again(self):
        _, _, touch = self.thread(thread="t7")
        self.reply(touch, T0 + timedelta(days=1))
        self.record(self.gmail_id, meta("g-7", "lead1@acme.example", "Re: Hello", T0 + timedelta(days=2), thread="t7"))
        self.assertEqual(self.waiting(), [])
        self.reply(touch, T0 + timedelta(days=3))  # they write again
        self.assertEqual(self.waiting(), [touch])
        [row] = replies_waiting(self.db)
        self.assertEqual((row.company, row.replied_at), ("Acme", iso(T0 + timedelta(days=3))))
        self.record(self.gmail_id, meta("g-8", "lead1@acme.example", "Re: Hello", T0 + timedelta(days=4), thread="t7"))
        self.assertEqual(self.waiting(), [])

    def test_answering_keeps_the_hold(self):
        cid, _, touch = self.thread(thread="t8")
        self.reply(touch, T0 + timedelta(days=1))
        self.db.execute("UPDATE company SET held_by_touch = ?, held_at = ? WHERE company_id = ?",
                        (touch, iso(T0 + timedelta(days=1)), cid))
        self.record(self.gmail_id, meta("g-9", "lead1@acme.example", "Re: Hello", T0 + timedelta(days=2), thread="t8"))
        self.assertEqual(self.touch(touch)["reply_kind"], "unsorted")
        self.assertEqual(self.touch(touch)["state"], "replied")
        self.assertEqual(self.db.execute("SELECT held_by_touch FROM company WHERE company_id = ?", (cid,)).fetchone()[0],
                         touch)

    def test_a_sorted_reply_never_waits_and_neither_does_a_reply_without_mail(self):
        _, _, sorted_touch = self.thread("Sorted", thread="t9")
        self.reply(sorted_touch, T0 + timedelta(days=1))
        self.db.execute("UPDATE touch SET reply_kind = 'interested' WHERE touch_id = ?", (sorted_touch,))
        # An imported reply: replied with no inbound row; his answer after its replied time answers it.
        _, _, imported = self.thread("Imported", thread="t10")
        self.db.execute("UPDATE touch SET state = 'replied', replied_at = ?, reply_kind = 'unsorted' WHERE touch_id = ?",
                        (iso(T0 + timedelta(days=1)), imported))
        self.assertEqual(self.waiting(), [])
        self.record(self.gmail_id, meta("g-10", "lead2@imported.example", "Re: Hello", T0 + timedelta(days=2),
                                        thread="t10"))
        self.assertEqual(self.waiting(), [])

    def test_newest_reply_first(self):
        _, _, older = self.thread("Older", thread="t11")
        _, _, newer = self.thread("Newer", thread="t12")
        self.reply(older, T0 + timedelta(days=1))
        self.reply(newer, T0 + timedelta(days=2))
        self.assertEqual(self.waiting(), [newer, older])


if __name__ == "__main__":
    unittest.main()
