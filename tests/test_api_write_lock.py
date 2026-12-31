"""#326: a write's answer is built after its transaction commits, so a slow answer never holds the store's write lock.

The Outbox writes answer with the thread as the whole list shows it (`outbox_detail`, seconds on the live store), and
pause and resume answer with the sending strip (`sending_status`). Built inside the write transaction, they held the
lock long enough that the crawler and the sender gave up on it ("database is locked"). Each test wraps the slow builder
so that, while it runs, a second connection tries to take the write lock with no wait at all.
"""
import sqlite3
from unittest import mock

from outreach.api.queries import outbox as outbox_queries
from outreach.api.queries import sending as sending_queries
from tests.test_api_approve import ApproveBase


class LockProbe:
    """Wraps a builder: each call first tries `BEGIN IMMEDIATE` on its own connection with no busy wait."""

    def __init__(self, db_path: str, real):
        self.db_path, self.real, self.free = db_path, real, []

    def __call__(self, *args, **kwargs):
        other = sqlite3.connect(self.db_path, timeout=0, isolation_level=None)
        try:
            other.execute("BEGIN IMMEDIATE")
            other.execute("ROLLBACK")
            self.free.append(True)
        except sqlite3.OperationalError:
            self.free.append(False)
        finally:
            other.close()
        return self.real(*args, **kwargs)


class OutboxAnswerAfterCommitTest(ApproveBase):
    def probe(self, module, name):
        p = LockProbe(self.settings.db_path, getattr(module, name))
        patcher = mock.patch.object(module, name, p)
        patcher.start()
        self.addCleanup(patcher.stop)
        return p

    def test_approve_builds_its_answer_with_the_write_lock_free(self):
        p = self.probe(outbox_queries, "outbox_detail")
        res = self.approve(key="lock-approve-1")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["item"]["state"], "approved")
        self.assertEqual(p.free, [True])

    def test_a_replay_builds_the_answer_again_and_matches(self):
        first = self.approve(key="lock-approve-2")
        p = self.probe(outbox_queries, "outbox_detail")
        again = self.approve(key="lock-approve-2")
        self.assertEqual((first.status_code, again.status_code), (200, 200))
        self.assertEqual(again.headers.get("Idempotent-Replay"), "true")
        self.assertEqual(again.json(), first.json())
        self.assertEqual(p.free, [True])

    def test_skip_builds_its_answer_with_the_write_lock_free(self):
        p = self.probe(outbox_queries, "outbox_detail")
        res = self.post(f"/api/messages/{self.mid}/skip", {"revision": 1}, key="lock-skip-1")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(p.free, [True])

    def test_a_key_stored_before_this_change_still_replays_its_stored_answer(self):
        """A key whose stored answer is the full thread (written before #326) replays it as it is."""
        first = self.approve(key="lock-approve-3")
        self.conn.execute("UPDATE api_request SET response = ? WHERE request_id = ?",
                          ('{"old": "answer"}', "lock-approve-3"))
        again = self.approve(key="lock-approve-3")
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json(), {"old": "answer"})
        self.assertEqual(first.status_code, 200)

    def test_a_busy_store_after_the_save_says_it_was_saved_and_the_same_key_shows_it(self):
        calls = []

        def locked(*args, **kwargs):
            calls.append(1)
            raise sqlite3.OperationalError("database is locked")

        with mock.patch.object(outbox_queries, "outbox_detail", locked):
            res = self.approve(key="lock-approve-4")
        self.assertEqual(res.status_code, 503, res.text)
        self.assertEqual(res.json()["code"], "busy")
        self.assertTrue(res.json()["message"].startswith("Saved."), res.json()["message"])
        self.assertEqual(len(calls), 2)  # tried once more before answering
        self.assertEqual(self.message()["state"], "approved")
        again = self.approve(key="lock-approve-4")
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.headers.get("Idempotent-Replay"), "true")
        self.assertEqual(again.json()["item"]["state"], "approved")

    def test_pause_and_resume_build_the_strip_with_the_write_lock_free(self):
        p = self.probe(sending_queries, "sending_status")
        paused = self.post("/api/sending/pause", {"revision": 1}, key="lock-pause-1")
        self.assertEqual(paused.status_code, 200, paused.text)
        self.assertEqual(paused.json()["state"], "paused_by_you")
        resumed = self.post("/api/sending/resume", {"revision": paused.json()["revision"]}, key="lock-resume-1")
        self.assertEqual(resumed.status_code, 200, resumed.text)
        self.assertEqual(p.free, [True, True])


if __name__ == "__main__":
    import unittest
    unittest.main()
