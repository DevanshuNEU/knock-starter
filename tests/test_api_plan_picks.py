import json

from outreach.outcomes.context import build_context
from outreach.store import log_touch
from tests import apiseed as s
from tests.apitest import ApiCase

DAY = "2026-11-10"  # NOW is 2026-11-10T15:14:00Z, Tuesday 10:14 in New York


def _context():
    return build_context(source="plan", lane="level_role", role_kind="engineer", role_age_days=3,
                         ranker_version="rk-1", signals={}, role_named=False)


class PicksCase(ApiCase):
    def setUp(self):
        super().setUp()
        c = self.conn
        c.execute("INSERT INTO daily_list(list_date, built_at, capacity) VALUES (?, '2026-11-10T13:00:00Z', 8)", (DAY,))
        self.ids, self.posts = {}, {}
        # On today's list: Beacon (an old role), Corvid (no role), and Aster (a new grad role first seen 6 hours ago)
        # at rank 3: the page shows Aster first.
        self.ids["Beacon"] = self.company("Beacon", 70, title="Platform Engineer", seen="2026-11-06T12:00:00Z",
                                          posted="2026-11-04")
        self.ids["Corvid"] = self.company("Corvid", 60)
        self.ids["Aster"] = self.company("Aster", 50, title="Software Engineer, New Grad",
                                         seen="2026-11-10T09:14:00Z", domain="aster.example")
        self.entries = {name: self.entry(name, rank) for rank, name in enumerate(("Beacon", "Corvid", "Aster"), 1)}
        # The bench pool.
        self.ids["Dune"] = self.company("Dune", 30, title="Software Engineer I", seen="2026-11-09T19:14:00Z",
                                        tier="swe1")
        self.ids["Ember"] = self.company("Ember", 80)
        self.ids["Fable"] = self.company("Fable", 20, title="Software Engineer II", seen="2026-11-10T13:14:00Z",
                                         tier="swe2")
        self.ids["Gale"] = self.company("Gale", 85)  # passed 3 days ago
        s.event(c, self.ids["Gale"], "pick_passed", "2026-11-07T15:00:00Z", actor="owner",
                detail={"reason": "too_big"})
        self.ids["Haven"] = self.company("Haven", 84)  # he applied there
        c.execute("INSERT INTO application(company_id, applied_on) VALUES (?, '2026-10-20')", (self.ids["Haven"],))
        self.ids["Iris"] = self.company("Iris", 83)  # a wave out 2 days ago
        pid = s.person(c, self.ids["Iris"], "Ana Bell", channel="linkedin")
        log_touch(c, person_id=pid, company_id=self.ids["Iris"], channel="linkedin_request",
                  sent_at="2026-11-08T15:00:00Z", context=_context(), idempotency_key="seed:iris")
        self.ids["Jolt"] = self.company("Jolt", 82)  # a no-go
        c.execute("INSERT INTO no_go(company_id, reason, source, created_at) VALUES (?, 'no_sponsorship', 'owner', "
                  "'2026-11-01T12:00:00Z')", (self.ids["Jolt"],))

    def company(self, name, score, *, title=None, seen=None, posted=None, tier="new_grad", domain=None):
        cid = s.company(self.conn, name)
        post = None
        if title is not None:
            post = s.posting(self.conn, cid, title, first_seen_at=seen, last_seen_at="2026-11-10T15:00:00Z",
                             url=f"https://jobs.example/{name.lower()}")
            if posted:
                self.conn.execute("UPDATE posting SET posted_on = ? WHERE posting_id = ?", (posted, post))
            s.decision(self.conn, post, level_tier=tier)
            self.posts[name] = post
        if domain:
            s.evidence(self.conn, cid, "domain", domain)
        s.score(self.conn, cid, {"live_role": float(score)}, best_posting_id=post)
        return cid

    def entry(self, name, rank):
        why = {"lane": "level_role", "reason": "Ranked high", "reason_sources": [], "signals": [], "role": None,
               "person": None, "channel_reason": "find_someone", "draft_id": None, "find_someone": None,
               "carried_from": None, "first_proposed": DAY, "rotation": None, "score": 50.0, "ranker_version": "rk-1"}
        return self.conn.execute(
            "INSERT INTO daily_list_entry(list_date, company_id, list_group, rank, state, posting_id, why, proposed_at, "
            "channel) VALUES (?, ?, 'level_role', ?, 'proposed', ?, ?, '2026-11-10T13:00:00Z', 'linkedin_request')",
            (DAY, self.ids[name], rank, self.posts.get(name), json.dumps(why))).lastrowid

    def count(self, sql, *args):
        return self.conn.execute(sql, args).fetchone()[0]
