"""Check by hand (2026-12-21): every big company Knock cannot read politely right now is listed with its careers page,
why, and when a posting of it last came through, so nothing is missed. Made-up companies on a fresh store."""
import unittest

from dataclasses import replace

from outreach.crawl.config import load_crawl_config
from outreach.pipeline.by_hand import by_hand
from tests import apiseed as s
from tests.apitest import ApiCase, NOW

RECENT = "2026-11-08T10:00:00Z"  # two days before NOW
OLD = "2026-10-20T10:00:00Z"  # three weeks before NOW


def listed(conn, cid, system="Avature", url="https://careers.example-big.com/jobs", low=10000):
    conn.execute("INSERT INTO big_employer(company_id, headcount_low, careers_system, careers_url, added_at, updated_at) "
                 "VALUES (?, ?, ?, ?, ?, ?)", (cid, low, system, url, s.T0, s.T0))


def good_board(conn, cid, ats="greenhouse", at=RECENT, **kw):
    bid = s.board(conn, cid, ats, last_read="ok", last_read_at=at, **kw)
    conn.execute("UPDATE board SET last_good_read_at = ? WHERE board_id = ?", (at, bid))
    return bid


class ByHandListTests(ApiCase):
    def names(self):
        return [c.name for c in by_hand(self.conn, NOW)]

    def test_a_listed_company_with_no_board_is_listed_with_its_careers_page(self):
        cid = s.company(self.conn, "Bigco Avature")
        listed(self.conn, cid)
        (row,) = by_hand(self.conn, NOW)
        self.assertEqual((row.company_id, row.name, row.careers_url, row.careers_system, row.last_posting_at),
                         (cid, "Bigco Avature", "https://careers.example-big.com/jobs", "Avature", None))
        self.assertEqual(row.why, "Knock has no reader for Avature")

    def test_a_company_not_on_the_list_is_never_listed(self):
        s.company(self.conn, "Smallco")
        self.assertEqual(self.names(), [])

    def test_a_board_read_well_this_week_keeps_it_off_and_an_old_good_read_puts_it_on(self):
        fine, stale = s.company(self.conn, "Fineco"), s.company(self.conn, "Staleco")
        listed(self.conn, fine)
        listed(self.conn, stale)
        good_board(self.conn, fine)
        good_board(self.conn, stale, at=OLD)
        (row,) = by_hand(self.conn, NOW)
        self.assertEqual(row.name, "Staleco")
        self.assertEqual(row.why, "Greenhouse has not had a good read since Oct 20")

    def test_a_refusing_site_says_since_when_and_what_it_said(self):
        cid = s.company(self.conn, "Refusedco")
        listed(self.conn, cid, system="Workday wd5")
        bid = s.board(self.conn, cid, "workday", "refusedco.wd5/External", last_read="error", error_streak=4)
        self.conn.execute("UPDATE board SET last_error = 'HTTP 429 from https://refusedco.wd5.myworkdayjobs.com', "
                          "last_good_read_at = ? WHERE board_id = ?", (OLD, bid))
        (row,) = by_hand(self.conn, NOW)
        self.assertTrue(row.why.startswith("Workday has not answered since "), row.why)
        self.assertTrue(row.why.endswith(": HTTP 429"), row.why)
        self.assertNotIn("https://", row.why)

    def test_a_careers_site_or_jobvite_board_read_this_week_keeps_it_off(self):
        # #7B: the once-a-day readers read these kinds; a site waiting for its first read says so in plain words.
        read, waiting = s.company(self.conn, "Phenomco"), s.company(self.conn, "Jobviteco")
        listed(self.conn, read, system="Phenom")
        listed(self.conn, waiting, system="Jobvite")
        good_board(self.conn, read, "careers_site", token="careers.phenomco.example")
        s.board(self.conn, waiting, "jobvite", "jobviteco")
        (row,) = by_hand(self.conn, NOW)
        self.assertEqual((row.name, row.why), ("Jobviteco", "Jobvite board waiting for its first read"))

    def test_a_reader_switched_off_says_so(self):
        cid = s.company(self.conn, "Offco")
        listed(self.conn, cid, system="SmartRecruiters")
        s.board(self.conn, cid, "smartrecruiters", "offco")
        (row,) = by_hand(self.conn, NOW)
        self.assertTrue(row.why.startswith("SmartRecruiters reading is off: "), row.why)

    def test_a_board_with_no_reader_yet_says_so(self):
        cid = s.company(self.conn, "Gemco")
        listed(self.conn, cid, system="Gem")
        s.board(self.conn, cid, "gem", "gemco")
        (row,) = by_hand(self.conn, NOW)
        self.assertEqual(row.why, "Knock has no Gem reader yet")

    def test_a_careers_system_not_identified_says_so_and_no_line_shows_an_iso_date(self):
        cid = s.company(self.conn, "Unknownco")
        listed(self.conn, cid, system="not identified", url=None)
        (row,) = by_hand(self.conn, NOW)
        self.assertEqual((row.why, row.careers_url), ("Its careers system is not identified yet", None))
        off = s.company(self.conn, "Offdateco")
        listed(self.conn, off, system="SmartRecruiters")
        s.board(self.conn, off, "smartrecruiters", "offdateco")
        cfg = load_crawl_config()
        cfg = replace(cfg, ats_off={**cfg.ats_off, "smartrecruiters": "robots.txt allows only one bot (checked 2026-10-23)"})
        whys = {r.name: r.why for r in by_hand(self.conn, NOW, cfg)}
        self.assertEqual(whys["Offdateco"], "SmartRecruiters reading is off: robots.txt allows only one bot (checked Oct 23)")

    def test_closed_removed_and_no_go_companies_are_left_out(self):
        for name, status in (("Closedco", "closed"), ("Removedco", "removed")):
            listed(self.conn, s.company(self.conn, name, status=status))
        nogo = s.company(self.conn, "Nogoco")
        listed(self.conn, nogo)
        self.conn.execute("INSERT INTO no_go(company_id, reason, source, created_at) VALUES (?, 'other', 'owner', ?)",
                          (nogo, s.T0))
        self.assertEqual(self.names(), [])

    def test_a_merged_company_counts_for_its_survivor_and_the_last_posting_spans_the_family(self):
        survivor = s.company(self.conn, "Survivor Big")
        dupe = s.company(self.conn, "Survivor Big Inc", status="removed", merged_into=survivor)
        listed(self.conn, dupe)
        s.posting(self.conn, survivor, first_seen_at="2026-11-01T09:00:00Z")
        s.posting(self.conn, dupe, first_seen_at="2026-11-05T09:00:00Z")
        (row,) = by_hand(self.conn, NOW)
        self.assertEqual((row.company_id, row.name, row.last_posting_at),
                         (survivor, "Survivor Big", "2026-11-05T09:00:00Z"))
        good_board(self.conn, dupe)
        self.assertEqual(self.names(), [])

    def test_the_list_is_by_name(self):
        for name in ("Zeta Big", "alpha Big", "Mid Big"):
            listed(self.conn, s.company(self.conn, name))
        self.assertEqual(self.names(), ["alpha Big", "Mid Big", "Zeta Big"])


class ByHandApiTests(ApiCase):
    def test_the_route_lists_them_and_writes_nothing(self):
        cid = s.company(self.conn, "Bigco Own Site")
        listed(self.conn, cid, system="own site", url="https://careers.example-own.com")
        before = self.conn.total_changes
        body = self.get("/api/jobs/by-hand").json()
        self.assertEqual(self.conn.total_changes, before)
        self.assertEqual(body["asOf"], NOW)
        self.assertEqual(body["companies"], [{
            "companyId": cid, "name": "Bigco Own Site", "careersUrl": "https://careers.example-own.com",
            "careersSystem": "own site", "why": "Knock has no reader for the company's own careers site", "lastPostingAt": None}])


if __name__ == "__main__":
    unittest.main()
