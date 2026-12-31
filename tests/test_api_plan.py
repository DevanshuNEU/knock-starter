import json
from datetime import date
from pathlib import Path

from outreach.drafts.checks import load_banned
from outreach.outcomes.context import build_context
from outreach.plan.build import build_plan
from outreach.plan.config import default_plan_config
from outreach.plan.drafts import confirm_reason, save_linkedin_draft
from outreach.plan.notecheck import load_unconfirmed
from outreach.plan.prospects import HANDOFF
from outreach.store import log_touch
from tests import apiseed as s
from tests.apitest import ApiCase

FIX = Path(__file__).resolve().parent / "fixtures" / "plan"
CFG = default_plan_config()
BANNED, _ = load_banned(FIX / "banned_phrases.txt", scopes=("both", "dm"))
UNCONFIRMED = load_unconfirmed(FIX / "me.md")
DAY = "2026-11-10"  # NOW is Tuesday 10:14 in New York
EARLIER = "2026-11-10T14:00:00Z"
REASON = "I read your post on the queue rewrite"
NOTE = f"Hi Lena, {REASON} and built a similar job runner. I would like to hear how your team works."
SEARCH = "https://www.linkedin.com/search/results/people/?keywords=Cerebrine%20software%20engineer"


def why(lane: str = "level_role", *, reason: str = "Hiring a new grad engineer", posting: tuple | None = None,
        person: tuple | None = None, find: bool = False, carried_from: str | None = None,
        first_proposed: str = DAY) -> dict:
    """A `why` with exactly #15's keys. `posting` is (id, title, url); `person` is (id, name, found_on url)."""
    role = None
    if posting is not None:
        role = {"posting_id": posting[0], "title": posting[1], "url": posting[2], "age_days": 3,
                "location": "Remote"}
    who = None
    if person is not None:
        who = {"person_id": person[0], "name": person[1], "title": "Software Engineer", "role_kind": "engineer",
               "fit": "team", "employer_check": "fresh",
               "found_on": {"label": "Team page", "url": person[2]} if person[2] else None}
    return {
        "lane": lane, "reason": reason,
        "reason_sources": [{"label": "Posting", "url": role["url"]}] if role else [],
        "signals": [], "role": role, "person": who, "channel_reason": "linkedin_default",
        "find_someone": {"search_url": SEARCH, "handoff": HANDOFF} if find else None,
        "draft_id": None, "carried_from": carried_from, "first_proposed": first_proposed, "rotation": None,
        "score": 50.0, "ranker_version": "rk-1",
    }


class PlanCase(ApiCase):
    """A plan of 7 rows for Tuesday 2026-11-10, as #33's default fixture: rows 1 and 2 done, row 5 with nobody,
    row 7 an email row. Tests of the writes reuse it."""

    def setUp(self):
        super().setUp()
        c = self.conn
        self.ids = {}
        self.people = {}
        self.postings = {}
        rows = [
            ("Resend", "Dana Whitfield", "Software Engineer, New Grad", "level_role"),
            ("Baseten", "Tomas Reyes", "Forward Deployed Engineer, New Grad", "level_role"),
            ("Pylon", "Lena Ortiz", "Software Engineer I", "level_role"),
            ("Inngest", "Jonah Park", "Software Engineer II", "level_role"),
            ("Cerebrine", None, "Member of Technical Staff", "level_role"),
            ("Turso", "Ines Duarte", "Software Engineering Intern", "intern_junior"),
            ("Mintlify", "Mia Chen", None, "reason_no_role"),
        ]
        for rank, (company, name, title, lane) in enumerate(rows, 1):
            cid = s.company(c, company)
            self.ids[company] = cid
            s.score(c, cid, {"role": 40.0, "team": 10.0}, lanes=(lane,))
            pid = post = None
            if title is not None:
                post = s.posting(c, cid, title, url=f"https://jobs.example/{company.lower()}")
                self.postings[company] = post
            channel = None
            if name is not None:
                if company == "Mintlify":
                    pid = s.person(c, cid, name, "founder", channel="email")
                    channel = "email"
                else:
                    slug = name.lower().replace(" ", "-")
                    pid = s.person(c, cid, name, "founder" if company == "Turso" else "engineer",
                                   channel="linkedin", linkedin_url=f"https://www.linkedin.com/in/{slug}")
                    channel = "linkedin_request"
                self.people[company] = pid
            self.entry(cid, rank, person_id=pid, channel=channel, posting_id=post, list_group=lane,
                       why=why(lane, posting=(post, title, f"https://jobs.example/{company.lower()}") if post else None,
                               person=(pid, name, f"https://{company.lower()}.example/team") if pid else None,
                               find=pid is None))
        for company in ("Resend", "Baseten"):
            self.request(company)
            self.apply(company)
        self.lena_note = save_linkedin_draft(
            c, person_id=self.people["Pylon"], body=NOTE, reason_line=REASON, saved_by="claude",
            facts=[{"text": "the queue rewrite", "label": "Blog", "url": "https://pylon.example/blog", "in_note": True},
                   {"text": "a team of 12", "label": "Team page", "url": "https://pylon.example/team",
                    "in_note": False}],
            cfg=CFG, banned=BANNED, unconfirmed=UNCONFIRMED)
        self.lena_note = confirm_reason(c, self.lena_note.draft_id, self.lena_note.revision, cfg=CFG, banned=BANNED,
                                        unconfirmed=UNCONFIRMED)
        self.jonah_note = save_linkedin_draft(
            c, person_id=self.people["Inngest"], body="Hi Jonah, I saw the Inngest step functions talk.",
            reason_line="I saw the Inngest step functions talk", saved_by="claude", facts=[], cfg=CFG,
            banned=BANNED, unconfirmed=UNCONFIRMED)
        self.email_touch = s.touch(c, self.people["Mintlify"])
        self.email_message = s.message(c, self.email_touch, 0, "drafted")

    # ------------------------------------------------------------------------------------------- seeding

    def entry(self, company_id: int, rank: int, *, person_id=None, channel=None, posting_id=None,
              list_group="level_role", why=None, state="proposed", list_date=DAY) -> int:
        self.conn.execute("INSERT INTO daily_list(list_date, built_at, capacity) VALUES (?, ?, 7) "
                          "ON CONFLICT(list_date) DO NOTHING", (list_date, "2026-11-10T13:00:00Z"))
        return self.conn.execute(
            "INSERT INTO daily_list_entry(list_date, company_id, list_group, rank, state, posting_id, why, proposed_at, "
            "decided_at, person_id, channel) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (list_date, company_id, list_group, rank, state, posting_id, json.dumps(why or {}),
             "2026-11-10T13:00:00Z", None if state == "proposed" else "2026-11-10T13:30:00Z", person_id,
             channel)).lastrowid

    def context(self, source: str = "plan") -> dict:
        return build_context(source=source, lane="level_role", role_kind="engineer", role_age_days=3,
                             ranker_version="rk-1", signals={}, role_named=True)

    def request(self, company: str, at: str = EARLIER, source: str = "plan") -> int:
        return log_touch(self.conn, person_id=self.people[company], company_id=self.ids[company],
                         channel="linkedin_request", sent_at=at, context=self.context(source),
                         idempotency_key=f"seed:{company}:request:{at}:{source}")

    def apply(self, company: str, at: str = EARLIER) -> int:
        return log_touch(self.conn, person_id=None, company_id=self.ids[company], channel="application",
                         posting_id=self.postings[company], sent_at=at, context=self.context(),
                         idempotency_key=f"seed:{company}:apply:{at}")

    def entry_id(self, company: str, list_date: str = DAY) -> int:
        return self.conn.execute("SELECT rowid FROM daily_list_entry WHERE list_date = ? AND company_id = ?",
                                 (list_date, self.ids[company])).fetchone()[0]

    def set_why(self, company: str, text: str) -> None:
        self.conn.execute("UPDATE daily_list_entry SET why = ? WHERE company_id = ?", (text, self.ids[company]))

    # ------------------------------------------------------------------------------------------- reading

    def ok(self, res) -> dict:
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()


class LeanTodayTests(ApiCase):
    """The lean Today must never take the day from the plan job (fix round 1)."""

    def seed(self) -> int:
        from tests.plan_seed import seed_person, seed_scored_company
        cid = seed_scored_company(self.conn, "Pylon", 90, ["level_role"], version="rk-1")
        seed_person(self.conn, cid, "Lena Ortiz", "engineer")
        return cid

    def test_a_today_read_before_the_plan_job_leaves_the_day_to_the_plan(self):
        from outreach.plan.build import build_plan
        self.seed()
        self.assertEqual(self.get("/api/today").status_code, 200)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM daily_list").fetchone()[0], 0)
        result = build_plan(self.conn, today=date(2026, 11, 10), read_boards=False)
        self.assertEqual(result.status, "built")

    def test_a_lean_built_list_is_available_on_today(self):
        self.seed()
        self.lean_today = True
        self.build()
        self.assertIsNone(self.get("/api/today").json()["notReady"])  # the lean list exists
        self.assertEqual(self.conn.execute("SELECT count(*) FROM daily_list_entry WHERE channel IS NULL").fetchone()[0], 1)
