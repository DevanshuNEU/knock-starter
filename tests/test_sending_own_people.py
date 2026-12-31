"""People he emailed by hand outside Knock (#354, knock-link plan Task 3.2): one grouped question, his Add or his
Dismiss. Scratch store; every address is fictional (example domains)."""
import unittest
from datetime import date

from outreach.drafts.followups import due_followups
from outreach.first_drafter.pick import read_pool
from outreach.sending import accounts, own_people
from outreach.sending.config import load_config
from outreach.sending.inbound import tracked_message_ids
from tests.sendtest import seed_email_person, seed_message, seed_sent
from tests.storetest import fresh_store, seed_company

CFG = load_config()
NOW = "2026-12-18T15:00:00Z"
LATER = "2026-12-20T15:00:00Z"


class OwnPeopleCase(unittest.TestCase):
    def setUp(self):
        self.db = fresh_store()
        self.rows = accounts.sync(self.db, CFG, NOW)
        self.school = self.rows[CFG.accounts[2].address].account_id
        self.acme = seed_company(self.db, "Acme")
        self.domain_fact(self.acme, "acme.example")
        self.n = 0

    def domain_fact(self, company_id: int, domain: str) -> None:
        self.db.execute("INSERT INTO evidence(company_id, fact, value, confidence, locked, source_kind, source_ref, "
                        "quote, recorded_at) VALUES (?, 'domain', ?, 'confirmed', 0, 'other', 'test', '', ?)",
                        (company_id, domain, NOW))

    def own(self, to: str, *, status: str = "unknown", sent_at: str = "2026-11-03T15:00:00Z", person_id=None,
            touch_id=None, match: str = "none", account_id: int | None = None) -> int:
        self.n += 1
        return self.db.execute(
            "INSERT INTO own_sent(account_id, msg_id, rfc_message_id, thread_id, to_addr, subject, sent_at, touch_id, "
            "person_id, match, status) VALUES (?, ?, ?, ?, ?, 'Hello', ?, ?, ?, ?, ?)",
            (account_id or self.school, f"m{self.n}", f"<own{self.n}@example.com>", f"t{self.n}", to, sent_at,
             touch_id, person_id, match, status)).lastrowid

    def groups(self):
        return {g.key: g for g in own_people.open_groups(self.db)}

    def add(self, *keys, now=NOW):
        return own_people.answer(self.db, list(keys), add=True, now=now, add_person=own_people.add_person)

    def dismiss(self, *keys, now=NOW):
        return own_people.answer(self.db, list(keys), add=False, now=now, add_person=own_people.add_person)


class GroupsTest(OwnPeopleCase):
    def test_unknown_people_group_by_company_then_by_domain(self):
        self.own("lead@acme.example")
        self.own("cto@acme.example", sent_at="2026-11-05T15:00:00Z")
        self.own("lead@acme.example", sent_at="2026-11-06T15:00:00Z")
        self.own("someone@delta.example")
        groups = self.groups()
        acme = groups[f"company:{self.acme}"]
        self.assertEqual((acme.name, acme.addresses, acme.emails, acme.last_sent),
                         ("Acme", ("cto@acme.example", "lead@acme.example"), 3, "2026-11-06T15:00:00Z"))
        self.assertTrue(acme.can_add)
        self.assertFalse(acme.likely_not_job)
        delta = groups["domain:delta.example"]
        self.assertEqual((delta.name, delta.company_id, delta.can_add, delta.likely_not_job),
                         ("delta.example", None, True, False))

    def test_obvious_non_job_mail_is_sorted_apart_but_still_asked(self):
        self.own("friend@yahoo.example")
        self.own("office@example.edu")
        self.own("noreply@zeta.example")
        self.own("test-abc123@srv1.mailcheck.example")
        self.own("reply-123@apply.workablemail.com")
        groups = self.groups()
        self.assertEqual(sorted(groups), ["domain:example.edu", "domain:mailcheck.example", "domain:workablemail.com",
                                          "domain:yahoo.example", "domain:zeta.example"])
        self.assertTrue(all(g.likely_not_job for g in groups.values()))
        self.assertFalse(groups["domain:yahoo.example"].can_add)  # no company to add a free-mail address to
        self.assertFalse(groups["domain:example.edu"].can_add)
        self.assertTrue(groups["domain:zeta.example"].can_add)

    def test_a_free_mail_domain_never_borrows_a_company_from_someone_there(self):
        seed_email_person(self.db, self.acme, "Lead at Acme", "lead.acme@yahoo.example")
        self.own("friend@yahoo.example")
        self.assertEqual(list(self.groups()), ["domain:yahoo.example"])

    def test_a_person_knock_knows_but_never_emailed_is_asked_under_their_company(self):
        gamma = seed_company(self.db, "Gamma")
        pid = seed_email_person(self.db, gamma, "Lead at Gamma", "lead@gamma.example")
        self.own("lead@gamma.example", status="known_person", person_id=pid, match="address")
        self.assertEqual(list(self.groups()), [f"company:{gamma}"])

    def test_a_person_knock_already_writes_to_is_not_asked(self):
        gamma = seed_company(self.db, "Gamma")
        pid = seed_email_person(self.db, gamma, "Lead at Gamma", "lead@gamma.example")
        seed_sent(self.db, pid, at="2026-11-01T15:00:00Z")
        touch = self.db.execute("SELECT touch_id FROM touch WHERE person_id = ?", (pid,)).fetchone()[0]
        self.own("lead@gamma.example", status="known_person", person_id=pid, touch_id=touch, match="address")
        other = seed_email_person(self.db, gamma, "Other at Gamma", "other@gamma.example")
        seed_message(self.db, other, state="approved")  # Knock's own first email waits: the Outbox is his place
        self.own("other@gamma.example", status="known_person", person_id=other, match="address")
        self.own("x@gamma.example", status="known_person", person_id=pid, touch_id=touch, match="thread")
        self.assertEqual(self.groups(), {})

    def test_a_closed_or_no_go_company_is_not_asked(self):
        beta = seed_company(self.db, "Beta")
        self.domain_fact(beta, "beta.example")
        self.db.execute("UPDATE company SET status = 'closed', close_reason = 'interview' WHERE company_id = ?",
                        (beta,))
        self.own("lead@beta.example")
        self.assertEqual(self.groups(), {})

    def test_answered_and_confirmed_rows_are_not_asked(self):
        self.own("lead@acme.example", status="answered")
        self.own("cto@acme.example", status="confirmed")
        self.assertEqual(self.groups(), {})


class DismissTest(OwnPeopleCase):
    def test_dismiss_hides_the_group(self):
        a = self.own("someone@delta.example")
        result = self.dismiss("domain:delta.example")
        self.assertEqual(result.dismissed, 1)
        self.assertEqual(self.groups(), {})
        self.assertEqual(self.db.execute("SELECT status FROM own_sent WHERE own_id = ?", (a,)).fetchone()[0],
                         "dismissed")
        self.assertEqual(self.db.execute("SELECT count(*) FROM person").fetchone()[0], 0)  # nothing added

    def test_dismissed_group_never_comes_back(self):
        self.own("someone@delta.example")
        self.dismiss("domain:delta.example")
        self.own("another@delta.example", sent_at="2026-12-19T15:00:00Z")  # the live read, days later
        self.own("lead@acme.example")
        self.assertEqual(list(self.groups()), [f"company:{self.acme}"])

    def test_dismissing_several_groups_at_once(self):
        self.own("friend@yahoo.example")
        self.own("office@example.edu")
        result = self.dismiss("domain:yahoo.example", "domain:example.edu")
        self.assertEqual(result.dismissed, 2)
        self.assertEqual(self.groups(), {})

    def test_a_group_that_is_not_waiting_is_refused(self):
        with self.assertRaises(own_people.OwnSentError) as caught:
            self.dismiss("domain:nowhere.example")
        self.assertEqual(caught.exception.code, "not_allowed")


class AddTest(OwnPeopleCase):
    def test_confirmed_hand_sent_person_never_gets_a_first_email(self):
        gamma = seed_company(self.db, "Gamma")
        known = seed_email_person(self.db, gamma, "Lead at Gamma", "lead@gamma.example")
        self.own("lead@gamma.example", status="known_person", person_id=known, match="address")
        self.own("cto@acme.example")
        self.assertIn(known, {p.person_id for p in read_pool(self.db).people})
        self.add(f"company:{gamma}", f"company:{self.acme}")
        new = self.db.execute("SELECT person_id FROM person WHERE email = 'cto@acme.example'").fetchone()[0]
        pool = {p.person_id for p in read_pool(self.db).people}
        self.assertNotIn(known, pool)
        self.assertNotIn(new, pool)
        self.assertEqual(due_followups(self.db, date(2027, 6, 1), days_ahead=365), [])
        for pid in (known, new):
            touch = self.db.execute("SELECT origin, state, first_sent_at FROM touch WHERE person_id = ?",
                                    (pid,)).fetchone()
            self.assertEqual(tuple(touch), ("import", "open", "2026-11-03T15:00:00Z"))
            msgs = self.db.execute("SELECT m.seq, m.state, m.gmail_message_id FROM message m JOIN touch t ON "
                                   "t.touch_id = m.touch_id WHERE t.person_id = ?", (pid,)).fetchall()
            self.assertEqual([tuple(m) for m in msgs], [(0, "sent", None)])  # no planned follow-up, never verified
        self.assertEqual(self.groups(), {})

    def test_confirm_reuses_existing_person_by_address(self):
        gamma = seed_company(self.db, "Gamma")
        known = seed_email_person(self.db, gamma, "Lead at Gamma", "lead@gamma.example")
        self.own("lead@gamma.example")  # recorded before Knock knew them: unknown then
        people = self.db.execute("SELECT count(*) FROM person").fetchone()[0]
        self.add(f"company:{gamma}")
        self.assertEqual(self.db.execute("SELECT count(*) FROM person").fetchone()[0], people)
        row = self.db.execute("SELECT status, person_id, touch_id FROM own_sent").fetchone()
        self.assertEqual((row[0], row[1]), ("confirmed", known))
        self.assertEqual(row[2], self.db.execute("SELECT touch_id FROM touch WHERE person_id = ?",
                                                 (known,)).fetchone()[0])

    def test_a_new_person_is_his_add_with_a_name_from_the_address(self):
        self.own("jane.q-doe@acme.example")
        self.own("jane.q-doe@acme.example", sent_at="2026-11-09T15:00:00Z")
        result = self.add(f"company:{self.acme}")
        self.assertEqual(result.added, ["Acme"])
        person = self.db.execute("SELECT name, role_kind, added_by, company_id, channel FROM person").fetchone()
        self.assertEqual(tuple(person), ("Jane Q Doe", "other", "owner", self.acme, "email"))
        statuses = [r[0] for r in self.db.execute("SELECT status FROM own_sent")]
        self.assertEqual(statuses, ["confirmed", "confirmed"])
        first = self.db.execute("SELECT rfc_message_id, sent_at FROM message").fetchone()
        self.assertEqual(tuple(first), ("<own1@example.com>", "2026-11-03T15:00:00Z"))  # the earliest email

    def test_a_reply_to_his_hand_email_is_tracked(self):
        self.own("lead@acme.example")
        self.add(f"company:{self.acme}")
        touch = self.db.execute("SELECT touch_id FROM touch").fetchone()[0]
        self.assertEqual(tracked_message_ids(self.db).get("<own1@example.com>"), touch)

    def test_a_domain_with_no_company_gets_one_added_by_hand(self):
        self.own("someone@delta.example")
        result = self.add("domain:delta.example")
        self.assertEqual(result.added, ["delta.example"])
        company = self.db.execute("SELECT c.company_id, c.name FROM company c JOIN person p ON "
                                  "p.company_id = c.company_id").fetchone()
        self.assertEqual(company[1], "delta.example")
        kinds = [r[0] for r in self.db.execute("SELECT kind FROM event WHERE entity = 'company' AND company_id = ?",
                                               (company[0],))]
        self.assertIn("added_by_hand", kinds)

    def test_a_company_added_from_the_catch_up_is_never_pursued(self):
        # He is already emailing people there by hand: Knock holds the company by his own thread, at the work tier
        # it works only when promoted, so no picker finds new people there and no drafter writes to anyone there.
        from outreach.drafts.followups import company_map, held_survivors
        from outreach.mcp.tools import Ctx
        from outreach.mcp.tools.reads import RankedInput, ranked_companies
        from outreach.sources.tiers import effective_tier
        from tests import apiseed
        self.own("someone@delta.example")
        self.add("domain:delta.example")
        cid, held_by = self.db.execute("SELECT c.company_id, c.held_by_touch FROM company c JOIN person p "
                                       "ON p.company_id = c.company_id").fetchone()
        touch = self.db.execute("SELECT touch_id FROM touch").fetchone()[0]
        self.assertEqual(held_by, touch)  # held by his own hand thread
        self.assertEqual(effective_tier(self.db, cid), 3)
        tier = self.db.execute("SELECT tier, promoted FROM work_tier WHERE company_id = ?", (cid,)).fetchone()
        self.assertEqual(tuple(tier), (3, 0))
        self.assertNotIn("promoted", [r[0] for r in self.db.execute(
            "SELECT kind FROM event WHERE entity = 'company' AND company_id = ?", (cid,))])
        self.assertIn(cid, held_survivors(company_map(self.db)))
        later = seed_email_person(self.db, cid, "New at Delta", "new@delta.example")  # someone added there later
        self.assertNotIn(later, {p.person_id for p in read_pool(self.db).people})
        self.assertNotIn(cid, read_pool(self.db).companies)
        apiseed.score(self.db, cid, {"a": 9})
        ranked = ranked_companies(Ctx(conn=self.db, now=NOW, today=date(2026, 12, 18)), RankedInput())
        self.assertTrue(ranked["ranked"])
        self.assertNotIn(cid, [c["company_id"] for c in ranked["companies"]])

    def test_adding_to_a_company_knock_already_has_leaves_the_company_as_it_was(self):
        before = tuple(self.db.execute("SELECT status, held_by_touch, revision FROM company WHERE company_id = ?",
                                       (self.acme,)).fetchone())
        self.own("lead@acme.example")
        self.add(f"company:{self.acme}")
        after = tuple(self.db.execute("SELECT status, held_by_touch, revision FROM company WHERE company_id = ?",
                                      (self.acme,)).fetchone())
        self.assertEqual(after, before)
        self.assertIsNone(self.db.execute("SELECT 1 FROM work_tier WHERE company_id = ?", (self.acme,)).fetchone())

    def test_a_group_with_no_company_to_add_to_is_refused(self):
        self.own("friend@yahoo.example")
        with self.assertRaises(own_people.OwnSentError) as caught:
            self.add("domain:yahoo.example")
        self.assertEqual(caught.exception.code, "not_allowed")
        self.assertEqual(self.db.execute("SELECT count(*) FROM person").fetchone()[0], 0)

    def test_adding_twice_is_refused(self):
        self.own("lead@acme.example")
        self.add(f"company:{self.acme}")
        with self.assertRaises(own_people.OwnSentError):
            self.add(f"company:{self.acme}")

    def test_a_bounced_address_is_never_asked(self):
        self.db.execute("INSERT INTO bounced_address(address, first_seen_at, source) VALUES ('gone@acme.example', ?, 'marked')",
                        (NOW,))
        self.own("gone@acme.example")
        self.assertEqual(self.groups(), {})


class NameTest(unittest.TestCase):
    def test_names_from_addresses(self):
        for address, name in (("jane.doe@x.example", "Jane Doe"), ("jdoe42@x.example", "Jdoe"),
                              ("careers@x.example", "Careers"), ("12345@x.example", "12345")):
            self.assertEqual(own_people.name_from_address(address), name)


if __name__ == "__main__":
    unittest.main()
