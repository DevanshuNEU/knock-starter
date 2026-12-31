"""The Interviewing questions and his answers (#349; knock-link ruling Dec 16: Knock never closes a company as
Interviewing by itself). A matched folder asks one short question per company; only his yes closes the company,
exactly as his own close with reason interview does; his no is remembered and never asked again; after a yes the
card asks the round and the next date, both skippable."""
import json
import unittest
from datetime import datetime, timezone

from outreach.api.queries.interviews import interview_closer
from outreach.interviews.answers import InterviewError, answer, save_details
from outreach.interviews.questions import list_questions
from outreach.review.triggers import sweep_needs_you
from outreach.sending.config import load_config
from outreach.sending.followups import sweep_stopped
from outreach.sending.status import queue_schedule
from tests import apiseed as seed
from tests.interviewseed import mock_root, staffed
from tests.storetest import fresh_store

NOW = "2026-12-16T15:00:00Z"


def _keys(prefix: str):
    return lambda n: f"{prefix}:{n}"


class QuestionsCase(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_store()
        self.addCleanup(self.conn.close)

    def company(self, cid):
        return self.conn.execute("SELECT * FROM company WHERE company_id = ?", (cid,)).fetchone()

    def say(self, root, folder, company_id, key="k1"):
        return answer(self.conn, root, folder, company_id, now=NOW, event_key=_keys(key),
                      close=interview_closer(self.conn, NOW, _keys(key)))


class AskTest(QuestionsCase):
    def test_a_matched_folder_asks_one_short_question(self):
        cid = staffed(self.conn, "Corvia")
        [q] = list_questions(self.conn, mock_root(("corvia", None)))
        self.assertEqual((q.folder, q.step, q.text), ("corvia", "interviewing", "Interviewing at Corvia?"))
        self.assertEqual([c.company_id for c in q.choices], [cid])

    def test_two_matching_companies_ask_which_one(self):
        a = staffed(self.conn, "Sunbury", people=2)
        b = staffed(self.conn, "Sunbury, Inc.", status="candidate")
        [q] = list_questions(self.conn, mock_root(("sunbury", None)))
        self.assertEqual((q.step, q.text), ("which", "Interviewing at Sunbury? Which one?"))
        self.assertEqual([(c.company_id, c.name, c.detail) for c in q.choices],
                         [(a, "Sunbury", "2 people, not emailed yet"), (b, "Sunbury, Inc.", "1 person, not emailed yet")])

    def test_the_detail_says_when_someone_there_was_emailed(self):
        staffed(self.conn, "Sunbury")
        b = staffed(self.conn, "Sunbury, Inc.", status="candidate")
        seed.send_first(self.conn, seed.touch(self.conn, seed.person(self.conn, b, name="Contact 7")))
        [q] = list_questions(self.conn, mock_root(("sunbury", None)))
        self.assertEqual([c.detail for c in q.choices], ["1 person, not emailed yet", "2 people, emailed"])

    def test_two_folders_for_one_company_ask_once(self):
        staffed(self.conn, "Retold AI")
        [q] = list_questions(self.conn, mock_root(("retold-ai", "Retold AI"), ("retold-brandon", "Retold AI")))
        self.assertEqual(q.folders, ("retold-ai", "retold-brandon"))

    def test_a_closed_or_removed_company_asks_nothing(self):
        staffed(self.conn, "Crusader", status="closed", close_reason="interview")
        staffed(self.conn, "Distell AI", status="removed")
        self.assertEqual(list_questions(self.conn, mock_root(("crusader", None), ("distell-ai", "Distell AI"))), [])

    def test_empty_record_short_key_and_unknown_folder_ask_nothing(self):
        seed.company(self.conn, "Stanhope")
        staffed(self.conn, "GM")
        root = mock_root(("stanhope", None), ("gm", None), ("akraya", None))
        self.assertEqual(list_questions(self.conn, root), [])

    def test_no_vault_folder_asks_nothing(self):
        staffed(self.conn, "Corvia")
        self.assertEqual(list_questions(self.conn, mock_root().joinpath("missing")), [])


class NothingClosesByItselfTest(QuestionsCase):
    def test_asking_writes_nothing(self):
        cid = staffed(self.conn, "Corvia")
        root = mock_root(("corvia", None))
        before = self.conn.total_changes
        list_questions(self.conn, root)
        list_questions(self.conn, root)
        self.assertEqual(self.conn.total_changes, before)
        self.assertEqual(self.company(cid)["status"], "working")

    def test_the_needs_you_sweep_closes_nothing(self):
        cid = staffed(self.conn, "Corvia")
        sweep_needs_you(self.conn, now=NOW)
        self.assertEqual(self.company(cid)["status"], "working")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM interview_answer").fetchone()[0], 0)


class YesTest(QuestionsCase):
    def test_yes_closes_as_interview_like_a_manual_close(self):
        cid = staffed(self.conn, "Corvia")
        person = seed.person(self.conn, cid, name="Contact 9")
        tid = seed.touch(self.conn, person)
        seed.send_first(self.conn, tid)
        planned = self.conn.execute(
            "INSERT INTO message(touch_id, seq, state, due_on, saved_by, created_at, updated_at) "
            "VALUES (?, 1, 'planned', '2026-12-18', 'sender', ?, ?)", (tid, seed.T0, seed.T0)).lastrowid
        other = seed.person(self.conn, cid, name="Contact 10")
        approved = seed.message(self.conn, seed.touch(self.conn, other), 0, "approved")
        root = mock_root(("corvia", None))

        result = self.say(root, "corvia", cid)

        self.assertEqual(result.closed, ["Corvia"])
        row = self.company(cid)
        self.assertEqual((row["status"], row["close_reason"], row["status_at"]), ("closed", "interview", NOW))
        self.assertIsNone(self.conn.execute("SELECT 1 FROM message WHERE message_id = ?", (planned,)).fetchone())
        [closed] = self.conn.execute("SELECT * FROM event WHERE kind = 'closed'").fetchall()
        self.assertEqual((closed["actor"], json.loads(closed["detail"])["reason"]), ("owner", "interview"))
        # The approved email now stops at the sender: the queue's own stop reason for a closed company.
        moment = datetime(2026, 12, 16, 15, tzinfo=timezone.utc)
        verdicts = queue_schedule(self.conn, moment, load_config())
        self.assertEqual(verdicts[approved].reason, "company_closed")
        sweep_stopped(self.conn, list(verdicts.values()), now=NOW)
        self.assertEqual(self.conn.execute("SELECT state FROM message WHERE message_id = ?",
                                           (approved,)).fetchone()[0], "skipped")

    def test_after_yes_the_card_asks_round_and_next_date(self):
        cid = staffed(self.conn, "Corvia")
        root = mock_root(("corvia", None))
        self.say(root, "corvia", cid)
        [q] = list_questions(self.conn, root)
        self.assertEqual((q.step, q.text, [c.company_id for c in q.choices]),
                         ("details", "Interviewing at Corvia", [cid]))

    def test_round_and_next_date_are_saved(self):
        cid = staffed(self.conn, "Corvia")
        root = mock_root(("corvia", None))
        self.say(root, "corvia", cid)
        save_details(self.conn, "corvia", round_="Technical", next_on="2026-12-19", skip=False, now=NOW,
                     event_key=_keys("d1"))
        row = self.conn.execute("SELECT * FROM interview_answer WHERE folder = 'corvia'").fetchone()
        self.assertEqual((row["answer"], row["company_id"], row["round"], row["next_on"], row["details_at"]),
                         ("yes", cid, "Technical", "2026-12-19", NOW))
        self.assertEqual(list_questions(self.conn, root), [])

    def test_round_alone_is_fine(self):
        cid = staffed(self.conn, "Corvia")
        root = mock_root(("corvia", None))
        self.say(root, "corvia", cid)
        save_details(self.conn, "corvia", round_="recruiter call", next_on=None, skip=False, now=NOW,
                     event_key=_keys("d1"))
        row = self.conn.execute("SELECT round, next_on FROM interview_answer").fetchone()
        self.assertEqual(tuple(row), ("recruiter call", None))

    def test_skipping_is_allowed(self):
        cid = staffed(self.conn, "Corvia")
        root = mock_root(("corvia", None))
        self.say(root, "corvia", cid)
        save_details(self.conn, "corvia", round_="", next_on=None, skip=True, now=NOW, event_key=_keys("d1"))
        row = self.conn.execute("SELECT round, next_on, details_at FROM interview_answer").fetchone()
        self.assertEqual(tuple(row), ("", None, NOW))
        self.assertEqual(list_questions(self.conn, root), [])

    def test_a_bad_date_or_long_round_is_refused(self):
        cid = staffed(self.conn, "Corvia")
        root = mock_root(("corvia", None))
        self.say(root, "corvia", cid)
        for round_, next_on in (("Technical", "2026-02-30"), ("Technical", "next week"), ("x" * 81, None),
                                ("", None)):
            with self.subTest(round_=round_, next_on=next_on):
                with self.assertRaises(InterviewError) as err:
                    save_details(self.conn, "corvia", round_=round_, next_on=next_on, skip=False, now=NOW,
                                 event_key=_keys("d1"))
                self.assertEqual(err.exception.code, "bad_request")

    def test_yes_for_one_of_two_closes_only_that_one(self):
        a = staffed(self.conn, "Sunbury")
        b = staffed(self.conn, "Sunbury, Inc.")
        root = mock_root(("sunbury", None))
        self.say(root, "sunbury", b)
        self.assertEqual((self.company(a)["status"], self.company(b)["status"]), ("working", "closed"))

    def test_yes_answers_every_folder_of_the_company(self):
        cid = staffed(self.conn, "Retold AI")
        root = mock_root(("retold-ai", "Retold AI"), ("retold-brandon", "Retold AI"))
        self.say(root, "retold-brandon", cid)
        rows = self.conn.execute("SELECT folder, answer, company_id FROM interview_answer ORDER BY folder").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("retold-ai", "yes", cid), ("retold-brandon", "yes", cid)])
        [q] = list_questions(self.conn, root)  # one details card for the company, not one per folder
        self.assertEqual(q.step, "details")
        save_details(self.conn, "retold-ai", round_="Onsite", next_on=None, skip=False, now=NOW, event_key=_keys("d"))
        self.assertEqual(list_questions(self.conn, root), [])

    def test_reopened_after_yes_is_never_asked_again(self):
        cid = staffed(self.conn, "Corvia")
        root = mock_root(("corvia", None))
        self.say(root, "corvia", cid)
        save_details(self.conn, "corvia", round_="", next_on=None, skip=True, now=NOW, event_key=_keys("d"))
        self.conn.execute("UPDATE company SET status = 'working', close_reason = NULL WHERE company_id = ?", (cid,))
        self.assertEqual(list_questions(self.conn, root), [])

    def test_a_company_that_is_not_a_choice_is_refused(self):
        staffed(self.conn, "Corvia")
        stranger = staffed(self.conn, "Hyperion")
        with self.assertRaises(InterviewError) as err:
            self.say(mock_root(("corvia", None)), "corvia", stranger)
        self.assertEqual(err.exception.code, "not_allowed")
        self.assertEqual(self.company(stranger)["status"], "working")

    def test_a_folder_with_no_question_is_refused(self):
        cid = staffed(self.conn, "Corvia")
        root = mock_root(("corvia", None))
        self.say(root, "corvia", cid)
        with self.assertRaises(InterviewError) as err:
            self.say(root, "corvia", cid, key="k2")
        self.assertEqual(err.exception.code, "not_allowed")


class NoTest(QuestionsCase):
    def test_no_is_remembered_and_never_asked_again(self):
        cid = staffed(self.conn, "Corvia")
        root = mock_root(("corvia", None))
        result = self.say(root, "corvia", None)
        self.assertEqual(result.closed, [])
        self.assertEqual(self.company(cid)["status"], "working")
        row = self.conn.execute("SELECT answer, company_id FROM interview_answer WHERE folder = 'corvia'").fetchone()
        self.assertEqual(tuple(row), ("no", None))
        self.assertEqual(list_questions(self.conn, root), [])
        staffed(self.conn, "Corvia, Inc.")  # a second match later: the folder still never asks
        self.assertEqual(list_questions(self.conn, root), [])

    def test_none_of_these_is_a_no(self):
        staffed(self.conn, "Sunbury")
        staffed(self.conn, "Sunbury, Inc.")
        root = mock_root(("sunbury", None))
        self.say(root, "sunbury", None)
        self.assertEqual(list_questions(self.conn, root), [])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM company WHERE status = 'closed'").fetchone()[0], 0)

    def test_no_follow_up_after_no(self):
        staffed(self.conn, "Corvia")
        root = mock_root(("corvia", None))
        self.say(root, "corvia", None)
        self.assertEqual(list_questions(self.conn, root), [])
        with self.assertRaises(InterviewError) as err:
            save_details(self.conn, "corvia", round_="Technical", next_on=None, skip=False, now=NOW,
                         event_key=_keys("d1"))
        self.assertEqual(err.exception.code, "not_allowed")


class OlderStoreTest(QuestionsCase):
    def test_a_store_without_the_answers_table_reads_as_no_answers(self):
        staffed(self.conn, "Corvia")
        self.conn.execute("DROP TABLE interview_answer")
        [q] = list_questions(self.conn, mock_root(("corvia", None)))
        self.assertEqual(q.text, "Interviewing at Corvia?")


if __name__ == "__main__":
    unittest.main()
