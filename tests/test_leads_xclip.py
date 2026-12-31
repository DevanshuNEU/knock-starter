"""Pasting an X post link (#341): one oEmbed read of that post, never an x.com page."""
import unittest
import urllib.parse

from outreach.leads.rules import load_leads_config
from outreach.leads.xclip import ClipRefused, clip, normalize_post_url, oembed_request_url, parse_oembed
from tests.fakes import FakeClient, json_response, status_response
from tests.storetest import fresh_store

T = "2026-11-30T15:00:00Z"
TEXT_HTML = ("We&#39;re hiring!<br><br>Remote frontend role for someone who ships fast with AI.<br><br>You&#39;ll "
             "build UI, turn ideas into working screens, and clean up what the agent gets wrong.<br><br>Interested? "
             "DM me with one thing you&#39;ve built.")


def oembed(handle: str, name: str, status_id: str, html_text: str = TEXT_HTML, date: str = "November 29, 2026"):
    return {"url": f"https://x.com/{handle}/status/{status_id}", "author_name": name,
            "author_url": f"https://x.com/{handle}", "provider_name": "X", "type": "rich",
            "html": (f'<blockquote class="twitter-tweet"><p lang="en" dir="ltr">{html_text}</p>&mdash; {name} '
                     f'(@{handle}) <a href="https://x.com/{handle}/status/{status_id}?ref_src=twsrc%5Etfw">{date}'
                     f'</a></blockquote>\n')}


class NormalizeTest(unittest.TestCase):
    def test_variants_become_one_link(self):
        for url in ("https://x.com/madeupcoder/status/1994512345678901234",
                    "https://twitter.com/madeupcoder/status/1994512345678901234?s=46&t=abc",
                    "mobile.x.com/madeupcoder/status/1994512345678901234/photo/1",
                    "  https://www.twitter.com/madeupcoder/status/1994512345678901234/  "):
            self.assertEqual(normalize_post_url(url), ("https://x.com/madeupcoder/status/1994512345678901234",
                                                       "madeupcoder", "1994512345678901234"), url)

    def test_not_a_post_is_refused(self):
        for url in ("https://x.com/madeupcoder", "https://x.com/search?q=hiring", "https://linkedin.com/in/x",
                    "https://evilx.com/a/status/1", "not a link", ""):
            with self.assertRaises(ClipRefused) as caught:
                normalize_post_url(url)
            self.assertEqual(caught.exception.message, "Paste a link to one post on X.")


class ParseTest(unittest.TestCase):
    def test_text_author_and_date(self):
        text, name, posted = parse_oembed(oembed("madeupcoder", "Edda Madeup", "1"))
        self.assertTrue(text.startswith("We're hiring!\n\nRemote frontend role"), text)
        self.assertTrue(text.endswith("DM me with one thing you've built."), text)
        self.assertEqual(name, "Edda Madeup")
        self.assertEqual(posted, "2026-11-29T00:00:00Z")

    def test_links_keep_their_text(self):
        text, _, _ = parse_oembed(oembed("a", "A", "1", 'Apply <a href="https://t.co/x">novra.design/careers</a>'))
        self.assertEqual(text, "Apply novra.design/careers")


class ClipTest(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_store()
        self.addCleanup(self.conn.close)

    def client_for(self, canonical: str, reply):
        return FakeClient({oembed_request_url(load_leads_config().oembed_url, canonical): reply})

    def test_stores_the_post(self):
        url = "https://x.com/madeupcoder/status/1994512345678901234"
        lead_id = clip(self.conn, self.client_for(url, json_response(oembed("madeupcoder", "Edda Madeup",
                                                                          "1994512345678901234"))), url + "?s=20", T)
        row = self.conn.execute("SELECT * FROM lead_post WHERE id = ?", (lead_id,)).fetchone()
        self.assertEqual((row["source"], row["source_key"], row["url"], row["post_url"]),
                         ("x_clip", "1994512345678901234", url, url))
        self.assertEqual((row["author_handle"], row["author_name"], row["verdict"], row["why"]),
                         ("madeupcoder", "Edda Madeup", "fit", "You picked it."))
        self.assertEqual(row["title"], "We're hiring!")
        self.assertEqual(row["warning"], "")
        self.assertEqual(row["posted_at"], "2026-11-29T00:00:00Z")

    def test_the_same_post_twice_returns_the_first_row(self):
        url = "https://x.com/madeupcoder/status/1"
        client = self.client_for(url, json_response(oembed("madeupcoder", "Edda Madeup", "1")))
        first = clip(self.conn, client, url, T)
        self.assertEqual(clip(self.conn, client, "https://twitter.com/madeupcoder/status/1", T), first)
        self.assertEqual(len(client.calls), 1)  # a post seen before is not read again

    def test_a_copy_by_another_author_is_marked(self):
        a, b = "https://x.com/madeupcoder/status/1", "https://x.com/virellevirelle/status/2"
        clip(self.conn, self.client_for(a, json_response(oembed("madeupcoder", "Edda Madeup", "1"))), a, T)
        copy = clip(self.conn, self.client_for(b, json_response(oembed("virellevirelle", "Virelle", "2"))), b, T)
        warning = self.conn.execute("SELECT warning FROM lead_post WHERE id = ?", (copy,)).fetchone()[0]
        self.assertEqual(warning, "Copy of @madeupcoder's post.")

    def test_no_role_named_is_kept_with_a_warning(self):
        url = "https://x.com/ab_workss/status/3"
        reply = json_response(oembed("ab_workss", "AB", "3", "We&#39;re hiring at Novra, who should we be working "
                                                              "with?<br><br>Drop your portfolio or tag the right person"))
        lead_id = clip(self.conn, self.client_for(url, reply), url, T)
        row = self.conn.execute("SELECT verdict, warning FROM lead_post WHERE id = ?", (lead_id,)).fetchone()
        self.assertEqual((row["verdict"], row["warning"]), ("fit", "No software role named in the post."))

    def test_deleted_or_private_post(self):
        url = "https://x.com/gone/status/9"
        for code in (404, 403):
            with self.assertRaises(ClipRefused) as caught:
                clip(self.conn, self.client_for(url, status_response(code)), url, T)
            self.assertEqual(caught.exception.message, "X would not show that post. It may be deleted or private.")

    def test_x_unreachable(self):
        url = "https://x.com/someone/status/9"
        with self.assertRaises(ClipRefused) as caught:
            clip(self.conn, self.client_for(url, status_response(500)), url, T)
        self.assertEqual(caught.exception.message, "Could not reach X. Try again in a minute.")

    def test_request_asks_oembed_for_the_canonical_link(self):
        got = oembed_request_url("https://publish.x.com/oembed", "https://x.com/a/status/1")
        parts = urllib.parse.urlsplit(got)
        self.assertEqual((parts.scheme, parts.netloc, parts.path), ("https", "publish.x.com", "/oembed"))
        self.assertEqual(urllib.parse.parse_qs(parts.query)["url"], ["https://x.com/a/status/1"])


if __name__ == "__main__":
    unittest.main()
