"""The approved address is locked (#9 audit and security fixes ruling, 2026-12-29): an email goes only to the address he
approved it for. A change to it sends the email back to drafts with the reason, whoever made the change and however."""
import json
import unittest
from datetime import timedelta

from outreach.sending import claim, precheck, queue
from tests import test_sending_precheck as tp
from tests import test_sending_tick as tt
from tests.sendtest import iso


class LockCase(tt.Base):
    """A whole sender run against a fake mailbox, with an approved email."""

    def setUp(self):
        super().setUp()
        self.mid = self.approve()

    def person(self, email):
        self.db.execute("UPDATE person SET email = ?, channel = ?, linkedin_reason = ? WHERE person_id = "
                        "(SELECT t.person_id FROM message m JOIN touch t USING (touch_id) WHERE m.message_id = ?)",
                        (email, "email" if email else "linkedin", None if email else "no_email", self.mid))

    def back(self, words):
        row = self.message(self.mid)
        self.assertEqual((row["state"], row["approved_to"], row["priority"]), ("drafted", None, "normal"))
        first = json.loads(row["checks"])[0]
        self.assertEqual((first["code"], first["severity"]), ("address_changed", "warn"))
        self.assertIn(self.emails[self.mid], first["detail"])
        self.assertIn(words, first["detail"])
        events = self.db.execute("SELECT detail FROM event WHERE entity = 'message' AND entity_id = ? "
                                 "AND kind = 'send_blocked'", (self.mid,)).fetchall()
        self.assertEqual([json.loads(e[0])["codes"] for e in events], [["address_changed"]])
        self.assertEqual(self.gmail.sent, [])

    def test_an_unchanged_address_sends_to_the_one_he_approved(self):
        self.tick()
        self.assertEqual([out.to for out, _, _ in self.gmail.sent], [self.emails[self.mid]])
        self.assertEqual(self.message(self.mid)["approved_to"], self.emails[self.mid])

    def test_a_changed_address_goes_back_to_drafts(self):
        self.person("someone.else@acme.test")
        report = self.tick()
        self.back("changed")
        self.assertTrue(any("went back to drafts" in line for line in report.lines), report.lines)
        self.assertEqual(self.runs()[-1]["status"], "ok")

    def test_a_cleared_address_goes_back_to_drafts(self):
        self.person(None)
        self.tick()
        self.back("removed")

    def test_cleared_and_filled_in_again_with_another_address(self):
        self.person(None)
        self.person("someone.else@acme.test")
        self.tick()
        self.back("changed")

    def test_cleared_and_filled_in_again_with_the_same_address_still_sends(self):
        self.person(None)
        self.person(self.emails[self.mid])
        self.tick()
        self.assertEqual([out.to for out, _, _ in self.gmail.sent], [self.emails[self.mid]])

    def test_an_approval_with_no_saved_address_never_sends(self):
        self.db.execute("UPDATE message SET approved_to = NULL WHERE message_id = ?", (self.mid,))
        self.tick()
        self.assertEqual((self.message(self.mid)["state"], self.gmail.sent), ("drafted", []))

    def test_it_goes_back_on_the_next_run_even_when_nothing_can_be_sent(self):
        """He sees it at once, not on the day the email's turn comes."""
        self.db.execute("UPDATE sender SET paused = 1, pause_kind = 'by_you', paused_at = ? WHERE sender_id = 1",
                        (iso(self.clock()),))
        self.person("someone.else@acme.test")
        self.tick()
        self.back("changed")

    def test_a_dry_run_changes_nothing(self):
        self.person("someone.else@acme.test")
        self.tick(dry_run=True)
        self.assertEqual(self.message(self.mid)["state"], "approved")

    def test_an_unclear_send_is_looked_for_at_the_address_it_went_to(self):
        self.gmail.fail_next_send(tt.GmailError("timeout", None, "the call timed out"))
        self.tick()
        self.person("someone.else@acme.test")
        self.assertEqual([u.to for u in claim.unclear(self.db, 1)], [self.emails[self.mid]])

    def test_a_retry_after_a_proven_miss_needs_the_same_address(self):
        self.gmail.fail_next_send(tt.GmailError("timeout", None, "the call timed out"))
        self.tick()
        self.person("someone.else@acme.test")
        self.clock.advance(minutes=30)
        self.tick()
        row = self.message(self.mid)
        self.assertEqual((row["state"], row["approved_to"], self.gmail.sent), ("drafted", None, []))


class RaceTest(tp.Base):
    """The change lands between the sender's pick and its claim."""

    def change(self, person, email="other@acme.test"):
        self.db.execute("UPDATE person SET email = ? WHERE person_id = ?", (email, person))

    def test_after_the_pick_the_check_before_the_claim_sends_it_back(self):
        person, mid = self.approve()
        q = self.queued(mid)
        self.change(person)
        self.assertEqual([b["code"] for b in self.step(q)], ["address_changed"])
        row = self.message(mid)
        self.assertEqual((row["state"], row["approved_to"]), ("drafted", None))
        self.assertEqual(self.gmail.calls, [])

    def test_after_that_check_the_claim_itself_refuses(self):
        person, mid = self.approve()
        q = self.queued(mid)
        self.assertIsNone(precheck.precheck(self.db, q, now=iso(self.clock()), banned=self.banned))
        self.change(person)
        got = claim.send_one(self.db, self.gmail, q, tp.CFG, now=iso(self.clock()), clock=self.clock, rng=self.rng,
                             account=tp.accounts.primary(self.db, tp.CFG))
        self.assertEqual((got, self.message(mid)["state"], self.gmail.calls), ("lost_race", "approved", []))

    def test_after_the_claim_it_still_goes_to_the_approved_address(self):
        person, mid = self.approve()
        account = tp.accounts.primary(self.db, tp.CFG)
        q = self.queued(mid)
        self.assertTrue(claim.claim(self.db, q, account, rfc_id="<a@x.test>", now=iso(self.clock())))
        approved = self.message(mid)["approved_to"]
        self.change(person)
        self.assertEqual(claim.outgoing_for(self.db, q, tp.CFG, "<a@x.test>", account).to, approved)

    def test_a_follow_up_is_locked_the_same_way(self):
        person, first = self.approve()
        self.assertEqual(self.step(self.queued(first)), "sent")
        tp.prove(self.db)
        self.clock.advance(days=8)
        self.db.execute("UPDATE message SET state = 'drafted', subject = 'Re: ' || (SELECT subject FROM message "
                        "WHERE seq = 0), body = ? WHERE seq = 1", (tp.body(3),))
        self.db.execute(f"UPDATE message SET state = 'approved', {tp.APPROVED_TO}, approved_at = ? WHERE seq = 1",
                        (iso(self.clock() - timedelta(hours=1)),))
        follow = self.db.execute("SELECT message_id FROM message WHERE seq = 1").fetchone()[0]
        self.change(person)
        self.assertEqual([b["code"] for b in self.step(self.queued(follow))], ["address_changed"])
        self.assertEqual((self.message(follow)["state"], len(self.gmail.sent)), ("drafted", 1))


if __name__ == "__main__":
    unittest.main()
