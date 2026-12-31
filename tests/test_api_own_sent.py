"""Sent outside Knock on the API (#354): `GET /api/own-sent` asks one grouped question on Jobs, and
`POST /api/own-sent/answer` is his Add or Dismiss. Scratch store; every address is fictional (example domains)."""
from outreach.first_drafter.pick import read_pool
from outreach.sending import accounts
from outreach.sending.config import load_config
from tests.apitest import NOW, ApiCase
from tests.sendtest import seed_email_person
from tests.storetest import seed_company

CFG = load_config()


class OwnSentApiTest(ApiCase):
    def setUp(self):
        super().setUp()
        accounts.sync(self.conn, CFG, NOW)
        self.acme = seed_company(self.conn, "Acme")
        self.conn.execute("INSERT INTO evidence(company_id, fact, value, confidence, locked, source_kind, source_ref, "
                          "quote, recorded_at) VALUES (?, 'domain', 'acme.example', 'confirmed', 0, 'other', 't', '', ?)",
                          (self.acme, NOW))
        self.n = 0

    def own(self, to: str, sent_at: str = "2026-11-03T15:00:00Z") -> None:
        self.n += 1
        self.conn.execute(
            "INSERT INTO own_sent(account_id, msg_id, rfc_message_id, thread_id, to_addr, subject, sent_at, match, "
            "status) VALUES (1, ?, ?, ?, ?, 'Hello', ?, 'none', 'unknown')",
            (f"m{self.n}", f"<own{self.n}@example.com>", f"t{self.n}", to, sent_at))

    def test_nothing_waiting_asks_nothing(self):
        res = self.get("/api/own-sent")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json(), {"text": "", "groups": [], "other": []})

    def test_the_question_is_one_sentence_with_groups(self):
        self.own("lead@acme.example")
        self.own("cto@acme.example", sent_at="2026-12-02T15:00:00Z")
        self.own("friend@yahoo.example", sent_at="2026-11-20T15:00:00Z")
        body = self.get("/api/own-sent").json()
        self.assertEqual(body["text"], "You emailed 3 people outside Knock since Nov 3. "
                                       "Add them so Knock never cold-emails them?")
        self.assertEqual(body["groups"], [{
            "key": f"company:{self.acme}", "name": "Acme", "detail": "2 people, last emailed Dec 2",
            "addresses": ["cto@acme.example", "lead@acme.example"], "canAdd": True}])
        self.assertEqual(body["other"], [{
            "key": "domain:yahoo.example", "name": "yahoo.example", "detail": "1 person, last emailed Nov 20",
            "addresses": ["friend@yahoo.example"], "canAdd": False}])
        for text in (body["text"], *(g["detail"] for g in body["groups"] + body["other"])):
            self.assertNotIn("\u2014", text)
            self.assertNotIn("\u2013", text)

    def test_reading_writes_nothing(self):
        self.own("lead@acme.example")
        before = self.conn.total_changes
        self.get("/api/own-sent")
        self.assertEqual(self.conn.total_changes, before)

    def test_add_makes_them_known_and_stops_cold_email(self):
        self.own("lead@acme.example")
        res = self.post("/api/own-sent/answer", {"keys": [f"company:{self.acme}"], "add": True})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json(), {"added": ["Acme"], "dismissed": 0})
        pid = self.conn.execute("SELECT person_id FROM person WHERE email = 'lead@acme.example'").fetchone()[0]
        self.assertNotIn(pid, {p.person_id for p in read_pool(self.conn).people})
        self.assertEqual(self.get("/api/own-sent").json()["groups"], [])

    def test_dismiss_is_remembered(self):
        self.own("friend@yahoo.example")
        res = self.post("/api/own-sent/answer", {"keys": ["domain:yahoo.example"], "add": False})
        self.assertEqual(res.json(), {"added": [], "dismissed": 1})
        self.own("other@yahoo.example", sent_at="2026-12-10T15:00:00Z")
        self.assertEqual(self.get("/api/own-sent").json(), {"text": "", "groups": [], "other": []})

    def test_adding_a_group_with_no_company_is_refused(self):
        self.own("friend@yahoo.example")
        res = self.post("/api/own-sent/answer", {"keys": ["domain:yahoo.example"], "add": True})
        self.assertEqual((res.status_code, res.json()["code"]), (409, "not_allowed"))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM person").fetchone()[0], 0)

    def test_an_answer_to_a_group_not_waiting_is_refused(self):
        res = self.post("/api/own-sent/answer", {"keys": ["domain:nowhere.example"], "add": False})
        self.assertEqual((res.status_code, res.json()["code"]), (409, "not_allowed"))

    def test_keys_are_required(self):
        res = self.post("/api/own-sent/answer", {"keys": [], "add": False})
        self.assertEqual(res.status_code, 400, res.text)
        res = self.post("/api/own-sent/answer", {"keys": ["domain:yahoo.example"]})
        self.assertEqual(res.status_code, 400, res.text)

    def test_a_person_known_and_never_emailed_is_asked_too(self):
        gamma = seed_company(self.conn, "Gamma")
        seed_email_person(self.conn, gamma, "Lead at Gamma", "lead@gamma.example")
        self.own("lead@gamma.example")
        [group] = self.get("/api/own-sent").json()["groups"]
        self.assertEqual((group["name"], group["canAdd"]), ("Gamma", True))
