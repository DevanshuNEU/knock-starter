"""The Posts page API (#341): the view, pasting an X link and his mark."""
import json
from pathlib import Path
from unittest import mock

from outreach.leads.dmtf import poll
from outreach.leads.rules import load_leads_config
from outreach.leads.store import record_poll
from outreach.leads.xclip import oembed_request_url
from tests.apitest import NOW, ApiCase
from tests.fakes import FakeClient, json_response, status_response
from tests.test_leads_xclip import oembed

SAMPLE = json.loads((Path(__file__).parent / "fixtures/leads/dmtf_sample.json").read_text(encoding="utf-8"))
POST = "https://x.com/madeupcoder/status/1994512345678901234"


class PostsCase(ApiCase):
    def view(self) -> dict:
        res = self.get("/api/posts")
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def clip(self, url: str, reply=None):
        client = FakeClient({oembed_request_url(load_leads_config().oembed_url, POST):
                             reply or json_response(oembed("madeupcoder", "Edda Madeup", "1994512345678901234"))})
        with mock.patch("outreach.leads.xclip.make_client", return_value=client):
            return self.post("/api/posts/clip", {"url": url}), client


class PostsView(PostsCase):
    def test_empty(self):
        body = self.view()
        self.assertEqual((body["asOf"], body["fit"], body["other"], body["otherCount"], body["poll"]),
                         (NOW, [], [], 0, None))
        self.assertEqual(len(body["searches"]), 6)
        self.assertTrue(body["searches"][0]["url"].startswith("https://x.com/search?q="))

    def test_groups_fit_and_other_and_shows_the_last_poll(self):
        poll(self.conn, FakeClient({load_leads_config().sample_url: json_response(SAMPLE)}), NOW, load_leads_config())
        record_poll(self.conn, "dmtf", at=NOW, ok=True, line="leads: read 10, added 10 (3 fit)")
        body = self.view()
        self.assertEqual({r["title"] for r in body["fit"]}, {
            "Engineers at Weave", "Founding Engineer at Stealth Startup (ex-Ramp founders)",
            "Backend Software Engineer (Go) at Phielia"})
        self.assertEqual(body["otherCount"], 7)
        self.assertEqual(len(body["other"]), 7)
        self.assertTrue(all(r["why"] for r in body["other"]))
        self.assertEqual(body["poll"], {"at": NOW, "ok": True, "line": "leads: read 10, added 10 (3 fit)"})
        weave = next(r for r in body["fit"] if r["title"] == "Engineers at Weave")
        self.assertEqual((weave["source"], weave["status"], weave["companyName"]), ("dmtf", "new", "Weave"))


class PostsClip(PostsCase):
    def test_clip_stores_and_answers_the_row(self):
        res, _ = self.clip(POST + "?s=20")
        self.assertEqual(res.status_code, 200, res.text)
        row = res.json()
        self.assertEqual((row["source"], row["postUrl"], row["authorHandle"], row["verdict"], row["why"]),
                         ("x_clip", POST, "madeupcoder", "fit", "You picked it."))
        self.assertEqual([r["leadId"] for r in self.view()["fit"]], [row["leadId"]])

    def test_clip_twice_reads_x_once(self):
        first, _ = self.clip(POST)
        again, client = self.clip("https://twitter.com/madeupcoder/status/1994512345678901234")
        self.assertEqual(again.json()["leadId"], first.json()["leadId"])
        self.assertEqual(client.calls, [])

    def test_not_a_post_is_refused_with_its_message(self):
        res, client = self.clip("https://x.com/madeupcoder")
        self.assertEqual(res.status_code, 422, res.text)
        self.assertEqual(res.json()["message"], "Paste a link to one post on X.")
        self.assertEqual(client.calls, [])

    def test_deleted_post_is_refused(self):
        res, _ = self.clip(POST, status_response(404))
        self.assertEqual(res.status_code, 422, res.text)
        self.assertEqual(res.json()["message"], "X would not show that post. It may be deleted or private.")
        self.assertEqual(self.view()["fit"], [])

    def test_outside_the_live_checkout_nothing_reaches_x(self):
        # Said outright, so the test means the same in a worktree and in the live checkout (where is_live() is true).
        with mock.patch("outreach.leads.xclip.live_checkout.is_live", return_value=False):
            res = self.post("/api/posts/clip", {"url": POST})
        self.assertEqual(res.status_code, 422, res.text)
        self.assertEqual(res.json()["message"], "Adding X posts works only in the live Knock.")


class PostsBlanks(PostsCase):
    def test_unknown_role_and_company_read_as_blank(self):
        self.conn.execute(
            "INSERT INTO lead_post(source, source_key, url, title, text, author_handle, author_role, company_name, "
            "first_seen_at, verdict, why) VALUES ('dmtf', 'k1', 'https://dmthefounder.com/jobs/a', 'Founding Engineer', "
            "'', 'fakefounder8', 'unknown', 'Unknown (stealth startup founded by Sam Fakename and Rob Fakename)', ?, 'fit', "
            "'Software role.')", (NOW,))
        self.conn.execute(
            "INSERT INTO lead_post(source, source_key, url, title, text, author_name, author_role, company_name, "
            "first_seen_at, verdict, why) VALUES ('dmtf', 'k2', 'https://dmthefounder.com/jobs/b', 'Backend Engineer', "
            "'', 'Phielia', 'Unknown', 'Phielia', ?, 'fit', 'Software role.')", (NOW,))
        rows = {r["title"]: r for r in self.view()["fit"]}
        stealth, phielia = rows["Founding Engineer"], rows["Backend Engineer"]
        self.assertEqual((stealth["authorRole"], stealth["companyName"]), (None, None))
        self.assertEqual((phielia["authorRole"], phielia["companyName"]), (None, "Phielia"))


class PostsMark(PostsCase):
    def test_mark_then_undo(self):
        lead = self.clip(POST)[0].json()["leadId"]
        res = self.post(f"/api/posts/{lead}/mark", {"status": "dm_sent"})
        self.assertEqual((res.status_code, res.json()), (200, {}))
        [row] = self.view()["fit"]
        self.assertEqual((row["status"], row["statusAt"]), ("dm_sent", NOW))
        self.post(f"/api/posts/{lead}/mark", {"status": "new"})
        self.assertEqual(self.view()["fit"][0]["status"], "new")

    def test_unknown_post(self):
        res = self.post("/api/posts/999/mark", {"status": "skipped"})
        self.assertEqual(res.status_code, 404, res.text)

    def test_bad_status(self):
        lead = self.clip(POST)[0].json()["leadId"]
        res = self.post(f"/api/posts/{lead}/mark", {"status": "sent"})
        self.assertEqual(res.status_code, 400, res.text)
