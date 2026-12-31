"""An email in doubt can be settled, by him only (#9 audit and security fixes ruling, 2026-12-29): he looks in Sent and
says whether it went out. Until he does it is never sent again, and it does not make every sender run `partial`."""
import json
from datetime import datetime, timedelta, timezone

from outreach.sending import claim, own_mail, proof
from outreach.sending.mail import GmailError, MessageMeta, Sent, SentAmbiguous
from outreach.store.writes import append_event
from tests import test_sending_tick as tt
from tests.sendtest import iso
from tests.test_api_approve import ApproveBase

RFC = "<unclear-1@knock.test>"


def say(db, mid: int, at: str, went_out: bool = True, actor: str = "owner") -> None:
    rfc = db.execute("SELECT pending_rfc_id FROM message WHERE message_id = ?", (mid,)).fetchone()[0]
    append_event(db, entity="message", entity_id=mid, kind="settled", actor=actor, at=at,
                 detail={"went_out": went_out}, idempotency_key=claim.settle_key(rfc))


class SenderTest(tt.Base):
    """What the sender's next run does with an email in doubt, before and after his answer."""

    def setUp(self):
        super().setUp()
        self.mid = self.approve()
        self.gmail.fail_next_send(GmailError("timeout", None, "the call timed out"))
        self.tick()
        self.rfc = self.message(self.mid)["pending_rfc_id"]
        self.clock.advance(minutes=31)

    def two_matches(self):
        first = Sent(gmail_message_id="g-first", thread_id="t-first", rfc_message_id="<first@acme.test>",
                     marker=self.rfc)

        def raise_it():
            raise SentAmbiguous("2 emails match", first=first)
        self.hooks["find_sent"] = raise_it

    def none_found(self, complete: bool):
        self.gmail.find_sent = lambda *a, **k: (None, complete)

    def test_two_matches_wait_for_him_and_the_run_is_ok(self):
        for _ in range(3):
            self.two_matches()
            report = self.tick()
            self.assertEqual(self.runs()[-1]["status"], "ok", report.lines)
            self.assertTrue(any("more than one email in Sent" in line for line in report.lines))
            self.assertEqual(self.message(self.mid)["state"], "send_unknown")
            self.clock.advance(minutes=11)
        self.assertEqual(self.gmail.sent, [])
        self.assertEqual(len(self.notices), 1)
        self.assertIn("Outbox", self.notices[0][1])

    def test_he_said_it_went_out_and_the_first_copy_is_taken(self):
        say(self.db, self.mid, iso(self.clock()))
        self.two_matches()
        self.tick()
        row = self.message(self.mid)
        self.assertEqual((row["state"], row["gmail_message_id"], row["rfc_message_id"]),
                         ("sent", "g-first", "<first@acme.test>"))
        self.assertEqual(self.gmail.sent, [])
        self.assertEqual(self.runs()[-1]["status"], "ok")

    def test_he_said_it_went_out_and_sent_shows_nothing(self):
        """His word stands: it is recorded sent, never failed and never sent again, and the account goes on."""
        say(self.db, self.mid, iso(self.clock()))
        self.none_found(True)
        self.tick()
        row = self.message(self.mid)
        self.assertEqual((row["state"], row["gmail_message_id"], row["rfc_message_id"]), ("sent", None, self.rfc))
        self.clock.advance(hours=2)
        self.tick()
        self.assertEqual(self.db.execute("SELECT count(*) FROM event WHERE kind = 'marker_missing'").fetchone()[0], 0)
        self.assertNotEqual(proof.phase(self.db, 1), proof.MISSING)
        self.assertEqual(self.gmail.sent, [])

    def test_an_unsure_search_is_tried_for_an_hour_then_his_word_stands(self):
        say(self.db, self.mid, iso(self.clock()))
        self.none_found(False)
        self.tick()
        self.assertEqual(self.message(self.mid)["state"], "send_unknown")
        self.clock.advance(minutes=61)
        self.tick()
        self.assertEqual(self.message(self.mid)["state"], "sent")

    def test_a_search_that_keeps_failing_does_not_hold_his_word_up_for_good(self):
        say(self.db, self.mid, iso(self.clock()))

        def fails(*a, **k):
            raise GmailError("timeout", None, "the call timed out")
        self.gmail.find_sent = fails
        self.tick()
        self.assertEqual(self.message(self.mid)["state"], "send_unknown")
        self.clock.advance(minutes=61)
        self.tick()
        self.assertEqual(self.message(self.mid)["state"], "sent")

    def test_an_unmarked_claim_waits_without_partial_and_his_word_settles_it(self):
        self.db.execute("DROP TRIGGER IF EXISTS event_no_update")
        self.db.execute("UPDATE event SET detail = json_remove(detail, '$.marker') WHERE idempotency_key = ?",
                        (f"claimed:{self.rfc}",))
        self.tick()
        self.assertEqual((self.message(self.mid)["state"], self.runs()[-1]["status"]), ("send_unknown", "ok"))
        say(self.db, self.mid, iso(self.clock()))
        self.clock.advance(minutes=2)
        self.tick()
        self.assertEqual(self.message(self.mid)["state"], "sent")

    def test_only_his_word_counts(self):
        for actor in ("claude", "sender", "system"):
            with self.subTest(actor=actor):
                self.db.execute("SAVEPOINT s")
                say(self.db, self.mid, iso(self.clock()), actor=actor)
                self.assertIsNone(claim.unclear(self.db, 1)[0].settled_at)
                self.db.execute("ROLLBACK TO s")
                self.db.execute("RELEASE s")

    def test_the_other_copy_is_not_taken_for_his_own_mail(self):
        say(self.db, self.mid, iso(self.clock()))
        self.two_matches()
        self.tick()
        row = self.message(self.mid)
        sent = datetime.strptime(row["sent_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)

        def copy(at):
            return MessageMeta(gmail_message_id="g-second", thread_id="", from_addr="me@acme.test",
                               to_addr=self.emails[self.mid], subject=row["subject"],
                               internal_ms=int(at.timestamp() * 1000), labels=("SENT",), headers={}, snippet="")
        self.assertTrue(own_mail.match_own(self.db, 1, copy(sent + timedelta(minutes=2))).knock)
        self.assertFalse(own_mail.match_own(self.db, 1, copy(sent + timedelta(days=2))).knock)

    def test_his_later_mail_with_that_subject_is_his_own_when_no_copy_was_found(self):
        say(self.db, self.mid, iso(self.clock()))
        self.none_found(True)
        self.tick()
        row = self.message(self.mid)
        self.assertEqual((row["state"], row["gmail_message_id"]), ("sent", None))
        later = MessageMeta(gmail_message_id="g-his", thread_id="", from_addr="me@acme.test",
                            to_addr=self.emails[self.mid], subject=row["subject"],
                            internal_ms=int((self.clock() + timedelta(days=2)).timestamp() * 1000), labels=("SENT",),
                            headers={}, snippet="")
        self.assertFalse(own_mail.match_own(self.db, 1, later).knock)


class ClickTest(ApproveBase):
    """`POST /api/messages/{id}/settle`: his answer on the Outbox."""
    CLAIMED = "2026-11-10T10:00:00Z"

    def setUp(self):
        super().setUp()
        self.assertEqual(self.approve().status_code, 200)
        self.in_doubt(self.CLAIMED)

    def in_doubt(self, claimed: str) -> None:
        self.conn.execute("UPDATE message SET state = 'sending', pending_rfc_id = ?, claimed_at = ? WHERE message_id = ?",
                          (RFC, claimed, self.mid))
        self.conn.execute("UPDATE message SET state = 'send_unknown', error = 'unclear', updated_at = ? "
                          "WHERE message_id = ?", (claimed, self.mid))
        append_event(self.conn, entity="message", entity_id=self.mid, kind="claimed", actor="sender", at=claimed,
                     detail={"pending_rfc_id": RFC, "marker": RFC}, idempotency_key=f"claimed:{RFC}")

    def settle(self, went_out: bool, revision: int = 2, key=None):
        return self.post(f"/api/messages/{self.mid}/settle", {"revision": revision, "wentOut": went_out}, key=key)

    def detail(self) -> dict:
        return self.get(f"/api/outbox/{self.touch}").json()

    def test_the_page_asks_him(self):
        got = self.detail()
        self.assertEqual((got["settle"], got["item"]["group"]), ("ask", "checking"))
        self.assertNotIn("Gmail", got["item"]["summary"])

    def test_it_went_out(self):
        res = self.settle(True)
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual((res.json()["settle"], res.json()["item"]["revision"]), ("recording", 3))
        self.assertEqual(self.message()["state"], "send_unknown")  # the sender records it, with the ids in Sent
        [event] = self.events("settled")
        self.assertEqual((event["actor"], json.loads(event["detail"])["went_out"]), ("owner", True))
        self.assertIsNotNone(claim.unclear(self.conn, 1)[0].settled_at)
        again = self.settle(False, revision=3)
        self.assertEqual((again.status_code, again.json()["code"]), (409, "not_allowed"), again.text)
        self.assertEqual(self.message()["state"], "send_unknown")

    def test_it_did_not_go_out(self):
        res = self.settle(False)
        self.assertEqual(res.status_code, 200, res.text)
        row = self.message()
        self.assertEqual((row["state"], row["approved_at"], row["approved_to"], row["pending_rfc_id"], row["claimed_at"],
                          row["error"], row["priority"]), ("drafted", None, None, None, None, "", "normal"))
        self.assertEqual((res.json()["item"]["group"], res.json()["settle"]), ("review", None))
        self.assertEqual([c["severity"] for c in json.loads(row["checks"]) if c["code"] == "unclear_send"], ["warn"])
        self.assertEqual(claim.unclear(self.conn, 1), [])
        self.assertEqual(self.approve(revision=row["revision"]).status_code, 200)  # only his new click sends it

    def test_too_soon_is_refused_while_knock_still_looks(self):
        # Claimed long ago, but the attempt only came back a moment ago (the Mac slept in between).
        self.conn.execute("UPDATE message SET updated_at = ? WHERE message_id = ?", ("2026-11-10T14:45:00Z", self.mid))
        self.assertIsNone(self.detail()["settle"])
        res = self.settle(False)
        self.assertEqual((res.status_code, res.json()["code"]), (409, "not_allowed"), res.text)
        self.assertEqual(self.message()["state"], "send_unknown")

    def test_only_an_email_in_doubt_and_only_at_the_revision_he_saw(self):
        self.assertEqual(self.settle(True, revision=1).json()["code"], "conflict")
        other = self.colleague()
        res = self.post(f"/api/messages/{other}/settle", {"revision": 1, "wentOut": True})
        self.assertEqual((res.status_code, res.json()["code"]), (409, "not_allowed"))
        self.assertEqual(self.events("settled"), [])
