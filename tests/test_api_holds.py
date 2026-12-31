"""The hold zone (Dec 21): approved emails a reply holds are parked once he handled the reply, and come back when
someone at that company writes again. `GET /api/holds` and the summary's counts. Scratch store, made-up companies."""
from tests import apiseed as s
from tests.apitest import ApiCase

REPLY = "2026-11-09T10:00:00Z"


class HoldZoneTest(ApiCase):
    def held_company(self, name="Fernvale", *, kind="unsorted", answered=None, approved=2):
        co = s.company(self.conn, name, "working")
        holder = s.touch(self.conn, s.person(self.conn, co), "replied", reply_kind=kind, replied_at=REPLY,
                         answered_at=answered)
        s.send_first(self.conn, holder)
        s.inbound(self.conn, holder, REPLY)
        self.conn.execute("UPDATE company SET held_by_touch = ?, held_at = ? WHERE company_id = ?", (holder, REPLY, co))
        for _ in range(approved):
            other = s.touch(self.conn, s.person(self.conn, co))
            s.message(self.conn, other, 0, "approved")
        return co, holder

    def zone(self):
        got = self.get("/api/holds")
        self.assertEqual(got.status_code, 200, got.text)
        body = got.json()
        return ({c["name"]: c["emails"] for c in body["parked"]["companies"]},
                {c["name"]: c["emails"] for c in body["back"]["companies"]})

    def test_a_reply_waiting_keeps_its_held_emails_on_his_list(self):
        self.held_company()
        self.assertEqual(self.zone(), ({}, {"Fernvale": 2}))

    def test_an_answered_or_sorted_reply_parks_them(self):
        self.held_company("Fernvale", answered="2026-11-09T12:00:00Z")
        self.held_company("Lumen", kind="not_now", approved=3)
        self.assertEqual(self.zone(), ({"Lumen": 3, "Fernvale": 2}, {}))
        summary = self.get("/api/summary").json()["outbox"]
        self.assertEqual((summary["parked"], summary["held"]),
                         ({"emails": 5, "companies": 2}, {"emails": 0, "companies": 0}))
        self.assertEqual(summary["approved"], 5)  # the Outbox's Approved group keeps its meaning

    def test_a_new_message_from_the_company_brings_them_back_until_he_answers(self):
        co, holder = self.held_company("Fernvale", kind="interested")
        self.assertEqual(self.zone(), ({"Fernvale": 2}, {}))
        s.inbound(self.conn, holder, "2026-11-12T09:00:00Z")
        self.assertEqual(self.zone(), ({}, {"Fernvale": 2}))
        self.conn.execute("UPDATE touch SET answered_at = '2026-11-12T11:00:00Z' WHERE touch_id = ?", (holder,))
        self.assertEqual(self.zone(), ({"Fernvale": 2}, {}))

    def test_messages_from_before_he_sorted_the_reply_stay_parked(self):
        co, holder = self.held_company("Fernvale", kind="not_now")
        s.inbound(self.conn, holder, "2026-11-12T09:00:00Z")
        self.assertEqual(self.zone(), ({}, {"Fernvale": 2}))
        s._insert(self.conn, "event", {"at": "2026-11-13T09:00:00Z", "recorded_at": "2026-11-13T09:00:00Z", "entity": "touch",
                                       "entity_id": holder,
                                       "company_id": co, "kind": "reply_kind_set", "actor": "owner",
                                       "detail": "{}"})
        self.assertEqual(self.zone(), ({"Fernvale": 2}, {}))  # he sorted it after reading that message
        s.inbound(self.conn, holder, "2026-11-14T09:00:00Z")
        self.assertEqual(self.zone(), ({}, {"Fernvale": 2}))

    def test_a_reply_from_someone_else_there_brings_them_back(self):
        co, _ = self.held_company("Fernvale", answered="2026-11-09T12:00:00Z")
        other = s.touch(self.conn, s.person(self.conn, co), "replied", reply_kind="unsorted",
                        replied_at="2026-11-12T09:00:00Z")
        s.send_first(self.conn, other)
        s.inbound(self.conn, other, "2026-11-12T09:00:00Z")
        self.assertEqual(self.zone(), ({}, {"Fernvale": 2}))
        self.assertEqual(self.get("/api/summary").json()["outbox"]["held"], {"emails": 2, "companies": 1})

    def test_reading_writes_nothing(self):
        self.held_company()
        before = self.conn.total_changes
        self.get("/api/holds")
        self.assertEqual(self.conn.total_changes, before)
