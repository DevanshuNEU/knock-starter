"""Approve all (`POST /api/outbox/approve-all`, #9 approve all ruling, 2026-12-28): his one click hands the drafts he ticked
to the server, which approves them one by one with the single approve's own code. Every draft gets the same checks and
answers, a refused one never stops the rest, and progress is what the store has."""
import contextlib
import json
import re
import sqlite3
import threading
import time
from unittest import mock

from outreach.api.services import approve_all
from outreach.api.services import outbox as service
from outreach.store.writes import append_event
from tests import apiseed as seed
from tests.apitest import NOW
from tests.test_api_approve import BODY, SUBJECT, ApproveBase, Resolver

PATH = "/api/outbox/approve-all"
TOPICS = ("a tracer that follows one request through four services", "a parser for old invoices that never crashed",
          "a small search index over my own notes in Rust", "a queue that drains itself before every deploy",
          "a nightly report that finds its own mistakes", "a scheduler for forty lab machines at my school",
          "a cache that cut one slow page to a tenth", "a linter for the SQL my team kept getting wrong")


def body(n: int) -> str:
    """A clean first email unlike the others at its company."""
    return "Hi Pat,\n\n" + f"Last year I built {TOPICS[n]}. ".join(["", "", f"It is number {n}. " * 3]) + "\n\nThanks,\nRobin"


class ApproveAllBase(ApproveBase):
    def setUp(self):
        super().setUp()
        self.mids = [self.mid]
        for n in range(1, 7):
            pid = seed.person(self.conn, self.acme, f"Person {n}", email=f"p{n}@acme.example")
            self.mids.append(seed.message(self.conn, seed.touch(self.conn, pid), 0, subject=f"Role {n}", body=body(n)))

    def start(self, mids=None, key="approve-all-1", revision=1):
        return self.post(PATH, {"drafts": [[m, revision] for m in (mids or self.mids)]}, key=key)

    def status(self) -> dict | None:
        res = self.get(PATH)
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["run"]

    def finish(self) -> dict:
        self.app.state.approvals.wait(20)
        return self.status()

    def states(self) -> dict[int, str]:
        return dict(self.conn.execute("SELECT message_id, state FROM message").fetchall())


class ApproveAllTest(ApproveAllBase):
    def test_one_click_approves_every_draft_he_ticked(self):
        res = self.start()
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual((res.json()["run"]["id"], res.json()["run"]["total"]), ("approve-all-1", 7))
        run = self.finish()
        self.assertEqual((run["state"], run["total"], run["done"], run["approved"], run["refused"]), ("done", 7, 7, 7, []))
        for mid in self.mids:
            row = self.message(mid)
            self.assertEqual((row["state"], row["approved_at"], row["revision"], row["priority"], row["urgent_at"]),
                             ("approved", NOW, 2, "normal", None))
        self.assertEqual({(e["entity_id"], e["actor"], e["idempotency_key"]) for e in self.events()},
                         {(m, "owner", f"approve-all-1:{m}:0") for m in self.mids})

    def test_every_draft_keeps_the_address_it_had_at_his_click(self):
        """One whose address changes while the run goes on stays a draft; the rest go on with theirs saved."""
        person = self.conn.execute("SELECT t.person_id FROM message m JOIN touch t ON t.touch_id = m.touch_id "
                                   "WHERE m.message_id = ?", (self.mids[3],)).fetchone()[0]
        real, changed = approve_all.Approvals.launch, []

        def launch(approvals, run_id):  # after the click is saved, before the run reads anything
            if not changed:
                changed.append(1)
                with contextlib.closing(sqlite3.connect(self.settings.db_path)) as conn, conn:
                    conn.execute("UPDATE person SET email = 'new@acme.example' WHERE person_id = ?", (person,))
            real(approvals, run_id)

        with mock.patch.object(approve_all.Approvals, "launch", launch):
            self.assertEqual(self.start().status_code, 200)
            run = self.finish()
        self.assertEqual((run["approved"], [r["messageId"] for r in run["refused"]]), (6, [self.mids[3]]))
        self.assertIn("address changed", run["refused"][0]["reason"])
        self.assertIsNone(self.message(self.mids[3])["approved_to"])
        self.assertEqual({self.message(m)["approved_to"] for m in self.mids if m != self.mids[3]},
                         {"pat@acme.example"} | {f"p{n}@acme.example" for n in (1, 2, 4, 5, 6)})

    def test_an_address_changed_since_the_page_loaded_is_not_approved(self):
        """The page showed him the old address: he has not seen the new one."""
        person = self.conn.execute("SELECT t.person_id FROM message m JOIN touch t ON t.touch_id = m.touch_id "
                                   "WHERE m.message_id = ?", (self.mids[3],)).fetchone()[0]
        self.conn.execute("UPDATE person SET email = 'new@acme.example' WHERE person_id = ?", (person,))
        self.conn.execute("INSERT INTO event(at, recorded_at, entity, entity_id, kind, actor, detail) VALUES "
                          "('2026-11-10T15:10:00Z', '2026-11-10T15:10:00Z', 'person', ?, 'updated', 'claude', ?)",
                          (person, json.dumps({"email": {"to": "new@acme.example"}})))
        drafts = [[m, 1] for m in self.mids]
        res = self.post(PATH, {"drafts": drafts, "seenAt": "2026-11-10T15:09:00Z"}, key="approve-old-1")
        self.assertEqual(res.status_code, 200, res.text)
        run = self.finish()
        self.assertEqual((run["approved"], [r["messageId"] for r in run["refused"]]), (6, [self.mids[3]]))
        self.assertIn("address changed", run["refused"][0]["reason"])
        self.post(PATH, {"drafts": [[self.mids[3], 1]], "seenAt": "2026-11-10T15:11:00Z"}, key="approve-new-1")
        self.assertEqual(self.finish()["approved"], 1)
        self.assertEqual(self.message(self.mids[3])["approved_to"], "new@acme.example")

    def test_it_writes_what_the_single_approve_writes(self):
        """Same row, same stored checks, same event: only the ids and the event key differ."""
        single, other = self.mids[1], self.mids[2]
        for mid in (single, other):
            self.conn.execute("UPDATE message SET body = ?, subject = 'One role' WHERE message_id = ?",
                              (BODY.replace("I build", "I'm passionate about"), mid))
        self.conn.execute("UPDATE message SET state = 'skipped' WHERE message_id IN (?, ?)", (self.mid, other))
        self.assertEqual(self.approve(single).status_code, 200)
        self.conn.execute("DELETE FROM api_request")
        want, event = dict(self.message(single)), dict(self.events()[0])
        # The same draft at another company, so the single approve's own email is not a colleague's copy.
        far = seed.person(self.conn, seed.company(self.conn, "Far", status="working"), "Pat Lee", email="pat@far.example")
        mid = seed.message(self.conn, seed.touch(self.conn, far), 0, subject="One role", body=want["body"])
        self.start([mid])
        self.assertEqual(self.finish()["approved"], 1)
        got = dict(self.message(mid))
        checks = [{c["code"]: c["severity"] for c in json.loads(row["checks"])} for row in (want, got)]
        self.assertEqual(checks[1] | {"subject_reused": "", "reused_sentence": ""},
                         checks[0] | {"subject_reused": "", "reused_sentence": ""})
        same = ("state", "approved_at", "priority", "urgent_at", "revision", "updated_at", "saved_by", "claimed_at")
        self.assertEqual({k: got[k] for k in same}, {k: want[k] for k in same})
        mine = dict(self.events()[1])
        self.assertEqual((mine["kind"], mine["actor"], mine["entity"], set(json.loads(mine["detail"]))),
                         (event["kind"], event["actor"], event["entity"], set(json.loads(event["detail"]))))

    def test_a_refused_draft_stays_a_draft_with_its_reason_and_the_rest_go(self):
        blocked, changed, bounced, skipped = self.mids[1:5]
        self.conn.execute("UPDATE message SET body = ? WHERE message_id = ?",
                          (body(1).replace("Last year", "I need visa sponsorship. Last year"), blocked))
        self.conn.execute("UPDATE message SET revision = 2 WHERE message_id = ?", (changed,))
        self.conn.execute("INSERT INTO bounced_address(address, first_seen_at, source) VALUES "
                          "('p3@acme.example', '2026-11-05T15:00:00Z', 'bounce')")
        self.conn.execute("UPDATE message SET state = 'skipped' WHERE message_id = ?", (skipped,))
        self.start()
        run = self.finish()
        self.assertEqual((run["state"], run["done"], run["approved"]), ("done", 7, 3))
        reasons = {r["messageId"]: r["reason"] for r in run["refused"]}
        self.assertEqual(set(reasons), {blocked, changed, bounced, skipped})
        self.assertIn("isa", reasons[blocked])
        self.assertEqual(reasons[changed], "The draft changed since you loaded it.")
        self.assertIn("bounced before", reasons[bounced])
        self.assertEqual(reasons[skipped], "Only a draft can be approved.")
        self.assertFalse([r for r in reasons.values() if "Nothing was" in r])
        [named] = [r for r in run["refused"] if r["messageId"] == blocked]
        self.assertEqual((named["personName"], named["companyName"]), ("Person 1", "Acme"))
        states = self.states()
        self.assertEqual([states[m] for m in (blocked, changed, bounced, skipped)], ["drafted", "drafted", "drafted", "skipped"])
        # The refused draft shows what approve saw, as after a single approve.
        self.assertTrue([c for c in json.loads(self.message(blocked)["checks"]) if c["severity"] == "block"])
        self.assertEqual(self.message(blocked)["revision"], 1)

    def test_near_copies_in_one_batch_are_refused_like_one_at_a_time(self):
        self.conn.execute("UPDATE message SET body = ? WHERE message_id IN (?, ?)", (body(1), self.mids[1], self.mids[2]))
        self.start()
        self.assertEqual({r["messageId"] for r in self.finish()["refused"]}, {self.mids[1], self.mids[2]})

    def test_a_write_by_someone_else_mid_run_is_seen(self):
        """The shared facts are read again when anyone else wrote: a no-go added after the run started stops the
        people it names, even in the moment between a chunk's checks and its write."""
        later = self.mids[4]
        person = self.conn.execute("SELECT t.person_id FROM message m JOIN touch t USING(touch_id) WHERE message_id = ?",
                                   (later,)).fetchone()[0]
        real, seen = approve_all.Approvals._check, []

        def check(this, conn, chunk, *args):
            found = real(this, conn, chunk, *args)
            if later in [mid for mid, *_ in chunk] and not seen:
                seen.append(1)
                other = sqlite3.connect(self.settings.db_path, isolation_level=None)  # another process's connection
                other.execute("INSERT INTO no_go(person_id, reason, source, created_at) VALUES (?, 'other', "
                              "'owner', ?)", (person, seed.T0))
                other.close()
            return found

        with mock.patch.object(approve_all.Approvals, "_check", check), mock.patch.object(approve_all, "CHUNK", 3):
            self.start()
            run = self.finish()
        self.assertTrue(seen)
        self.assertEqual([r["messageId"] for r in run["refused"]], [later])
        self.assertEqual(self.states()[later], "drafted")

    def test_no_check_runs_while_the_store_is_locked(self):
        """The sender waits at most 5 seconds for the store, so only the writes themselves hold it."""
        inside = []
        real = service.run_checks

        def checks(conn, *args, **kwargs):
            other = sqlite3.connect(self.settings.db_path, timeout=0, isolation_level=None)
            try:
                other.execute("BEGIN IMMEDIATE")
                other.execute("ROLLBACK")
            except sqlite3.OperationalError:
                inside.append(1)
            finally:
                other.close()
            return real(conn, *args, **kwargs)

        with mock.patch.object(service, "run_checks", checks):
            self.start()
            self.assertEqual(self.finish()["approved"], 7)
        self.assertEqual(inside, [])

    def test_mail_servers_are_looked_up_once_each_and_outside_the_lock(self):
        def free():
            other = sqlite3.connect(self.settings.db_path, timeout=0, isolation_level=None)
            other.execute("BEGIN IMMEDIATE")
            other.execute("ROLLBACK")
            other.close()

        resolver = Resolver(None, check=free)  # no answer: never stored, so the store alone would ask 7 times
        self.mx_resolvers[:] = [resolver]
        self.start()
        self.assertEqual(self.finish()["approved"], 7)
        self.assertEqual(resolver.asked, ["acme.example"])

    def test_a_busy_store_waits_and_goes_on(self):
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.assertEqual(self.start(key="approve-all-busy").json()["code"], "busy")
        finally:
            self.conn.execute("ROLLBACK")
        self.assertIsNone(self.status())
        gate = threading.Event()
        real = approve_all.Approvals._write

        def write(this, *args):
            gate.set()
            return real(this, *args)

        with mock.patch.object(approve_all.Approvals, "_write", write), mock.patch.object(approve_all, "BUSY_WAIT", 0.01):
            self.conn.execute("BEGIN")
            self.start()
            self.assertTrue(gate.wait(10))
            self.conn.execute("ROLLBACK")
            self.assertEqual(self.finish()["approved"], 7)


class ProgressTest(ApproveAllBase):
    def held(self, after: int):
        """Runs one draft at a time and stops for the test after `after` of them; returns (reached, go on)."""
        reached, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)
        real, n = approve_all.Approvals._write, []

        def write(this, *args):
            if len(n) == after:
                reached.set()
                go.wait(20)
            n.append(1)
            return real(this, *args)

        for patch in (mock.patch.object(approve_all.Approvals, "_write", write), mock.patch.object(approve_all, "CHUNK", 1)):
            patch.start()
            self.addCleanup(patch.stop)
        return reached, go

    def test_progress_is_what_the_store_has(self):
        reached, go = self.held(3)
        self.start()
        self.assertTrue(reached.wait(10))
        run = self.status()
        self.assertEqual((run["state"], run["total"], run["done"], run["approved"]), ("running", 7, 3, 3))
        self.assertEqual(sum(s == "approved" for s in self.states().values()), 3)
        go.set()
        self.assertEqual(self.finish()["approved"], 7)

    def test_stop_keeps_what_is_approved_and_leaves_the_rest(self):
        reached, go = self.held(2)
        self.start()
        self.assertTrue(reached.wait(10))
        res = self.post(PATH + "/stop")
        self.assertEqual(res.status_code, 200, res.text)
        go.set()
        run = self.finish()
        self.assertEqual((run["state"], run["done"], run["approved"], run["total"]), ("stopped", 3, 3, 7))
        self.assertEqual(sorted(self.states().values()), ["approved"] * 3 + ["drafted"] * 4)

    def test_one_run_at_a_time(self):
        reached, go = self.held(1)
        self.start()
        self.assertTrue(reached.wait(10))
        res = self.start(key="approve-all-2")
        self.assertEqual((res.status_code, res.json()["code"]), (409, "not_allowed"))
        # The same click sent again (a retry) is the same run.
        self.assertEqual(self.start().json()["run"]["id"], "approve-all-1")
        go.set()
        self.assertEqual(self.finish()["approved"], 7)
        self.assertEqual(len(self.events()), 7)

    def test_a_restart_halfway_keeps_what_was_approved_and_says_so(self):
        reached, go = self.held(3)
        self.start()
        self.assertTrue(reached.wait(10))
        old = self.app.state.approvals
        self.build()  # a new process: nothing of the run is in memory
        run = self.status()
        self.assertEqual((run["state"], run["total"], run["done"], run["approved"]), ("interrupted", 7, 3, 3))
        old.stop()
        go.set()
        old.wait(10)

    def test_a_click_sent_again_after_a_restart_starts_nothing(self):
        self.start()
        self.finish()
        self.conn.execute("UPDATE message SET state = 'drafted', approved_at = NULL WHERE message_id = ?", (self.mid,))
        self.build()
        res = self.start()
        self.assertEqual((res.status_code, res.json()["run"]["state"]), (200, "done"))
        self.app.state.approvals.wait(5)
        self.assertEqual(self.states()[self.mid], "drafted")

    def test_the_result_is_there_after_a_restart(self):
        self.conn.execute("UPDATE message SET revision = 2 WHERE message_id = ?", (self.mids[3],))
        self.start()
        want = self.finish()
        self.build()
        self.assertEqual(self.status(), want)
        self.assertEqual([r["messageId"] for r in want["refused"]], [self.mids[3]])

    def test_an_error_ends_the_run_and_says_so(self):
        with mock.patch.object(approve_all.Approvals, "_check", side_effect=RuntimeError("boom")), \
                self.assertLogs("outreach.api", "ERROR"):
            self.start()
            run = self.finish()
        self.assertEqual((run["state"], run["done"], run["approved"]), ("failed", 0, 0))
        self.assertEqual(set(self.states().values()), {"drafted"})
        self.assertEqual(self.start(key="approve-all-2").status_code, 200)  # the next click works
        self.assertEqual(self.finish()["approved"], 7)

    def test_the_app_stays_quick_while_it_works_and_is_true_when_it_ends(self):
        cache = self.app.state.view_cache
        self.addCleanup(cache.close)
        reached, go = self.held(2)
        self.start()
        self.assertTrue(reached.wait(10))
        first = self.get("/api/outbox").content
        computed = cache.computed
        # An event of another writer, as each approval of the run is: with no run it computes the view afresh.
        append_event(self.conn, entity="sender", entity_id=1, kind="notified", actor="sender")
        self.assertEqual(self.get("/api/outbox").content, first)
        self.assertEqual(cache.computed, computed)
        cache.version.bump()  # his own write
        self.get("/api/outbox")
        self.assertEqual(cache.computed, computed + 1)
        go.set()
        self.finish()
        self.assertEqual(self.get("/api/outbox").json()["counts"]["approved"], 7)

    def test_the_outbox_shows_the_run_at_once(self):
        self.get("/api/outbox")
        self.start()
        self.finish()
        self.assertEqual(self.get("/api/outbox").json()["counts"]["approved"], 7)


class OnlyHisClickTest(ApproveAllBase):
    def test_a_foreign_page_cannot_start_it(self):
        for headers in ({"Origin": "https://evil.example"}, {"Origin": ""}, {"Content-Type": "text/plain"}):
            with self.subTest(headers=headers):
                res = self.post(PATH, {"drafts": [[self.mid, 1]]}, headers=headers)
                self.assertGreaterEqual(res.status_code, 400)
        self.app.state.approvals.wait(5)
        self.assertEqual(set(self.states().values()), {"drafted"})

    def test_it_takes_only_a_list_of_drafts(self):
        for drafts in ([], [[self.mid]], [[self.mid, 0]], [[self.mid, 1, 1]], [[self.mid, 1], [self.mid, 1]], "all", None):
            with self.subTest(drafts=drafts):
                self.assertEqual(self.post(PATH, {"drafts": drafts}).status_code, 400)
        self.assertIsNone(self.status())

    def test_the_whole_list_fits_a_closing_page(self):
        """A page that closes inside the undo window may send at most 64 KB; 5,000 drafts are well under it."""
        text = json.dumps({"drafts": [[15000 + n, 12] for n in range(5000)]}, separators=(",", ":"))
        self.assertLess(len(text), 60_000)

    def test_no_tool_names_it(self):
        import outreach.mcp
        from pathlib import Path
        for path in Path(outreach.mcp.__file__).parent.rglob("*.py"):
            self.assertIsNone(re.search(r"approve_all|approve-all", path.read_text()), path)
