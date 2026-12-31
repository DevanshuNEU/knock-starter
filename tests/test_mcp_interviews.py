"""Interview outcomes on the agent tools: `job_search` lists the live interviews, the calls ahead and the recent
outcomes in one read, and `company`, `person`, `contact_check`, `ranked_companies` and `knock_status` say the same
thing. A company that said no is never live. Called through the official SDK client on a scratch store with a fixed
clock (Wednesday 2026-12-23, noon in New York). Every company here is made up."""
import unittest

from outreach.mcp.server import build_server
from tests import apiseed as seed
from tests.mcptest import McpCase, fingerprint

NOW = "2026-12-23T17:00:00Z"
RECORDED = "2026-12-21T22:13:15Z"


class InterviewCase(McpCase):
    def setUp(self):
        super().setUp()
        self.server = build_server(path=self.path, clock=lambda: NOW)

    def interviewed(self, name: str, stage: str = "first_call", outcome: str = "", first: str | None = None,
                    source: str = "prep folder", recorded: str = RECORDED, status: str = "candidate", **cols) -> int:
        cid = seed.company(self.db, name, status, **cols)
        self.db.execute("INSERT INTO interview_record(company_id, channel, stage, outcome, source, first_call_on, "
                        "recorded_at) VALUES (?, 'inbound', ?, ?, ?, ?, ?)",
                        (cid, stage, outcome, source, first, recorded))
        return cid

    def mail_call(self, company_id: int, at: str | None, status: str = "kept") -> int:
        return self.db.execute(
            "INSERT INTO interview_call(company_id, status, call_at, minutes, channel, stage, signal, found_at, "
            "decided_at) VALUES (?, ?, ?, 20, 'inbound', 'first_call', 'calendar_booked', ?, ?)",
            (company_id, status, at, RECORDED, None if status == "new" else RECORDED)).lastrowid

    def interview(self, company_id: int) -> dict | None:
        return self.ok("company", {"company_id": company_id})["interview"]

    def names(self, rows) -> list[str]:
        return [r["company"] for r in rows]


class OutcomeTest(InterviewCase):
    def test_a_rejected_company_says_so_with_its_date_and_is_never_live(self):
        cid = self.interviewed("Fernworks", "rejected", "Rejected Dec 21 after the head of engineering round",
                               "2026-12-11")
        got = self.interview(cid)
        self.assertEqual((got["outcome"], got["stage"], got["outcome_on"], got["outcome_on_from"], got["next_call"]),
                         ("rejected", "Rejected", "2026-12-21", "note", None))
        self.assertIn("head of engineering", got["note"])
        out = self.ok("job_search")
        self.assertEqual((out["live"], self.names(out["recent_outcomes"])), ([], ["Fernworks"]))

    def test_every_stage_that_ends_it_has_its_own_word(self):
        for stage, word in (("offer", "offer"), ("closed_by_him", "withdrawn"), ("ghosted", "ghosted")):
            with self.subTest(stage=stage):
                self.assertEqual(self.interview(self.interviewed(f"Co {stage}", stage))["outcome"], word)
        self.assertEqual(self.ok("job_search")["live"], [])

    def test_a_no_in_the_note_counts_even_when_the_stage_was_left_at_first_call(self):
        cid = self.interviewed("Dockside", outcome="Recruiter cancelled the Dec 22 call, then declined to put the owner "
                                                   "forward.",
                               source="mail: the owner's pick Dec 21, their final no Dec 22 5:17am",
                               recorded="2026-12-22T15:06:59Z")
        got = self.interview(cid)
        self.assertEqual((got["outcome"], got["outcome_from"], got["outcome_on"]), ("rejected", "note", "2026-12-22"))
        self.assertEqual(self.ok("job_search")["live"], [])

    def test_the_date_beside_the_no_is_read_and_not_another_date_in_the_note(self):
        cid = self.interviewed("Pinehall", "rejected",
                               "Technical review Thu Dec 10 1:30pm, then a no on Dec 14 with no feedback.",
                               recorded="2026-12-22T16:39:33Z")
        self.assertEqual(self.interview(cid)["outcome_on"], "2026-12-14")

    def test_with_no_date_in_the_note_the_day_it_was_recorded_is_given_and_named_so(self):
        got = self.interview(self.interviewed("Quarry", "rejected", "Not a fit"))
        self.assertEqual((got["outcome_on"], got["outcome_on_from"]), ("2026-12-21", "recorded"))

    def test_a_month_ahead_of_the_record_is_last_year(self):
        got = self.interview(self.interviewed("Oldtown", "rejected", "Rejected Dec 30 after the screen"))
        self.assertEqual(got["outcome_on"], "2025-12-30")

    def test_a_first_call_long_ago_or_with_no_next_step_is_no_result_and_not_live(self):
        for name, note, first in (("Aged", "", "2026-08-26"), ("Undated", "", None),
                                  ("Stalled", "Stalled after the first call, outcome unknown", "2026-12-10"),
                                  ("Ended", "Ended on sending the owner's resume, no next step", "2026-12-03")):
            with self.subTest(name=name):
                got = self.interview(self.interviewed(name, outcome=note, first=first))
                self.assertEqual((got["outcome"], got["outcome_on"]), ("no_result", None))
        out = self.ok("job_search")
        self.assertEqual((out["live"], out["counts"]["no_result"]), ([], 4))

    def test_a_first_call_in_the_last_30_days_with_no_answer_yet_is_live(self):
        self.interviewed("Fresh", "past_first_call", "Resume forwarded to the CTO", "2026-12-14")
        self.assertEqual(self.names(self.ok("job_search")["live"]), ["Fresh"])

    def test_a_later_call_he_kept_keeps_an_older_interview_live(self):
        cid = self.interviewed("Later", "past_first_call", first="2026-10-01")
        self.assertEqual(self.interview(cid)["outcome"], "no_result")
        self.mail_call(cid, "2026-12-18T16:00:00Z")
        self.assertEqual(self.interview(cid)["outcome"], "live")

    def test_a_company_closed_as_interview_with_no_record_still_answers(self):
        cid = seed.company(self.db, "Unrecorded", "closed", close_reason="interview")
        got = self.interview(cid)
        self.assertIsNone(got["stage"])
        self.assertIn(got["outcome"], ("live", "no_result"))

    def test_a_company_with_no_interview_has_none(self):
        self.assertIsNone(self.interview(seed.company(self.db, "Acme", "candidate")))


class NextCallTest(InterviewCase):
    def test_a_first_call_date_ahead_is_the_next_call_with_the_note_that_holds_its_time(self):
        cid = self.interviewed("Bookshop", outcome="20 minute coordinator call booked for Mon Dec 28 11:30am ET",
                               first="2026-12-28")
        self.assertEqual(self.interview(cid)["next_call"],
                         {"on": "2026-12-28", "when": "Mon Dec 28", "at_utc": None, "change_waiting": None})
        out = self.ok("job_search")
        self.assertEqual((self.names(out["live"]), self.names(out["upcoming_calls"])), (["Bookshop"], ["Bookshop"]))
        self.assertIn("11:30am ET", out["upcoming_calls"][0]["note"])

    def test_a_kept_call_gives_the_moment(self):
        cid = self.interviewed("Bookshop", first="2026-12-28")
        self.mail_call(cid, "2026-12-28T16:30:00Z")
        got = self.interview(cid)["next_call"]
        self.assertEqual((got["when"], got["at_utc"]), ("Mon Dec 28 11:30am ET", "2026-12-28T16:30:00Z"))

    def test_the_date_he_saved_on_jobs_counts_too(self):
        cid = self.interviewed("Harbor", first="2026-12-01")
        self.db.execute("INSERT INTO interview_answer(folder, answer, company_id, round, next_on, details_at, "
                        "answered_at) VALUES ('harbor', 'yes', ?, 'Onsite', '2027-01-05', ?, ?)",
                        (cid, RECORDED, RECORDED))
        self.assertEqual(self.interview(cid)["next_call"]["on"], "2027-01-05")

    def test_a_call_already_past_is_not_ahead(self):
        cid = self.interviewed("Passed", first="2026-12-22")
        self.assertIsNone(self.interview(cid)["next_call"])

    def test_a_cancel_waiting_for_his_click_is_said_on_the_call(self):
        cid = self.interviewed("Bookshop", first="2026-12-28")
        self.db.execute("INSERT INTO call_change(company_id, kind, old_on, signal, found_at) "
                        "VALUES (?, 'cancel', '2026-12-28', 'their_reply', ?)", (cid, NOW))
        self.assertEqual(self.interview(cid)["next_call"]["change_waiting"], "cancel")

    def test_a_call_booked_at_a_company_that_said_no_is_listed_with_the_no_and_is_not_live(self):
        cid = self.interviewed("Fernworks", "rejected", "Rejected Dec 21")
        self.mail_call(cid, "2026-12-29T16:00:00Z")
        out = self.ok("job_search")
        self.assertEqual((out["live"], out["upcoming_calls"][0]["outcome"]), ([], "rejected"))

    def test_a_call_from_mail_he_has_not_confirmed_is_listed_apart(self):
        cid = seed.company(self.db, "Newcall", "working")
        self.mail_call(cid, "2026-12-30T15:00:00Z", status="new")
        out = self.ok("job_search")
        self.assertEqual((out["upcoming_calls"], self.names(out["unconfirmed_calls"])), ([], ["Newcall"]))
        self.assertEqual(out["unconfirmed_calls"][0]["when"], "Wed Dec 30 10am ET")


class JobSearchTest(InterviewCase):
    def test_recent_outcomes_are_the_last_30_days_newest_first(self):
        self.interviewed("Edge", "rejected", "Rejected Nov 23 after the take-home")
        self.interviewed("Older", "rejected", "Rejected Nov 22")
        self.interviewed("Newer", "rejected", "Rejected Dec 14")
        out = self.ok("job_search")
        self.assertEqual(self.names(out["recent_outcomes"]), ["Newer", "Edge"])
        self.assertEqual((out["counts"]["companies"], out["counts"]["rejected"]), (3, 3))

    def test_an_offer_stays_listed_however_old(self):
        self.interviewed("Offered", "offer", "Offer Sep 1 by phone")
        self.assertEqual(self.names(self.ok("job_search")["recent_outcomes"]), ["Offered"])

    def test_it_writes_nothing_and_takes_no_input(self):
        self.interviewed("Fernworks", "rejected")
        before = fingerprint(self.db)
        self.ok("job_search")
        self.assertEqual(fingerprint(self.db), before)
        self.assertEqual(self.error("job_search", {"approve": True})["code"], "bad_input")

    def test_nothing_recorded_is_empty_lists(self):
        out = self.ok("job_search")
        self.assertEqual((out["live"], out["upcoming_calls"], out["recent_outcomes"], out["counts"]["companies"]),
                         ([], [], [], 0))


class OtherToolsTest(InterviewCase):
    def test_person_and_contact_check_carry_the_company_outcome(self):
        cid = self.interviewed("Fernworks", "rejected", "Rejected Dec 21")
        pid = seed.person(self.db, cid, "Pat Lee")
        self.assertEqual(self.ok("person", {"person_id": pid})["company"]["interview"]["outcome"], "rejected")
        self.assertEqual(self.ok("contact_check", {"company": "Fernworks"})["interview"]["outcome"], "rejected")

    def test_a_merged_id_answers_with_the_survivor_outcome(self):
        keep = self.interviewed("Fernworks", "rejected", "Rejected Dec 21")
        old = seed.company(self.db, "Fernworks Inc", "removed", merged_into=keep)
        self.assertEqual(self.interview(old)["outcome"], "rejected")

    def test_ranked_companies_carries_it(self):
        cid = self.interviewed("Fernworks", "rejected", "Rejected Dec 21")
        seed.score(self.db, cid, {"role": 5.0})
        (row,) = self.ok("ranked_companies")["companies"]
        self.assertEqual(row["interview"]["outcome"], "rejected")

    def test_knock_status_carries_the_same_picture_as_job_search(self):
        self.interviewed("Fernworks", "rejected", "Rejected Dec 21")
        self.interviewed("Bookshop", first="2026-12-28")
        self.assertEqual(self.ok("knock_status")["job_search"], self.ok("job_search"))


if __name__ == "__main__":
    unittest.main()
