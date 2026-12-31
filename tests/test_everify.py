"""E-Verify by lookup for the jobs he is about to apply to (job plan step 7, his ruling of Dec 21).

The search's politeness (declared User-Agent, robots.txt first, the gap between requests, the first refusal ends it),
reading its answer, one lookup per company at most 20 a New York day with a gap between lookups, a refusal stopping the
day, the fact stored once with its source and date, and Apply today re-ranking the row. A fake web and a fresh store:
nothing here reaches the network or a live path.
"""
import json
import unittest

from outreach.everify import match, run as everify_run
from outreach.everify.hand import record_hand
from outreach.everify.search import HOST, PAGE, REQUEST_GAP_S, TOO_MANY, Disallowed, Refused, Search
from outreach.net import USER_AGENT, FetchError, Response
from tests.test_pipeline_apply_today import H5, H20, ApplyTodayCase
from tests.test_pipeline_joblist import NOW

COLUMNS = ("Employer", "Doing Business As", "Account Status", "Date Enrolled", "Date Terminated",
           "Hiring Site Locations")


def record(employer, status="Open", enrolled="1/21/2026", dba="", states="CA", sites=1, terminated=""):
    return {"Employer": employer, "Doing Business As": dba, "Account Status": status, "Date Enrolled": enrolled,
            "Date Terminated": terminated, "Hiring Site Locations": states, "SUM(Number of Hiring Sites)": sites}


def tableau_answer(rows, seg=1):
    """A command answer as the dashboard sends it: the Employer List's columns as indices into a value segment."""
    strings, cols = [], []
    for name in COLUMNS:
        idx = []
        for r in rows:
            idx.append(len(strings))
            strings.append(r[name])
        cols.append(({"fn": name, "fieldCaption": name, "dataType": "cstring"}, idx))
    cols.append(({"fn": "sites", "fieldCaption": "SUM(Number of Hiring Sites)", "dataType": "integer"},
                 list(range(len(rows)))))
    visual = {"vizData": {"paneColumnsData": {
        "vizDataColumns": [c for c, _ in cols],
        "paneColumnsList": [{"vizPaneColumns": [{"valueIndices": i} for _, i in cols]}]}}}
    return {"vqlCmdResponse": {
        "layoutStatus": {"zones": {"7": {"worksheet": "Employer List", "presModelHolder": {"visual": visual}}}},
        "dataDictionary": {"dataSegments": {str(seg): {"dataColumns": [
            {"dataType": "cstring", "dataValues": strings},
            {"dataType": "integer", "dataValues": [r["SUM(Number of Hiring Sites)"] for r in rows]}]}}}}}


class FakeWeb:
    """The search's host, answering each request by its path. `answers[name]` is a list of rows per search, or a
    Response to send instead; `refuse_at` refuses the n-th request (1 based) with `refusal`."""

    def __init__(self, answers=None, robots=(404, ""), refuse_at=None, refusal=429):
        self.answers = answers or {}
        self.robots = robots
        self.refuse_at, self.refusal = refuse_at, refusal
        self.sent = []  # (method, url, headers, at)
        self.now = 0.0

    def clock(self):
        return self.now

    def sleep(self, s):
        self.now += s

    def _answer(self, method, url, body=b""):
        if self.refuse_at is not None and len(self.sent) == self.refuse_at:
            if self.refusal == "timeout":
                raise FetchError("timeout")
            return Response(self.refusal, url, b"slow down", {})
        if url.endswith("/robots.txt"):
            return Response(self.robots[0], url, self.robots[1].encode(), {})
        if method == "GET":
            return Response(200, url, b"<html>dashboard</html>", {})
        if "startSession" in url:
            return Response(200, url, json.dumps({"sessionid": "S1", "vizql_root": "/vizql/w/WB/v/Dashboard",
                                                  "showParams": "{}"}).encode(), {})
        if "bootstrapSession" in url:
            boot = json.dumps({"secondaryInfo": {"presModelMap": {"dataDictionary": {"dataSegments": {
                "0": {"dataColumns": []}}}}}})
            return Response(200, url, f"{len(boot)};{boot}".encode(), {})
        if url.endswith("relative-date-filter"):
            return Response(200, url, b"{}", {})
        name = body.decode().split('name="patternFilterString"\r\n\r\n', 1)[1].split("\r\n", 1)[0]
        got = self.answers.get(name, [])
        if isinstance(got, Response):
            return got
        if got == TOO_MANY:
            visual = {"vqlCmdResponse": {"layoutStatus": {"zones": {"7": {
                "worksheet": "Employer List", "presModelHolder": {"visual": {"other": 1}}}}}}}
            return Response(200, url, json.dumps(visual).encode(), {})
        return Response(200, url, json.dumps(tableau_answer(got)).encode(), {})

    def get(self, url, headers=None, **kw):
        self.sent.append(("GET", url, dict(headers or {}), self.now))
        return self._answer("GET", url)

    def post(self, url, body, headers=None):
        self.sent.append(("POST", url, dict(headers or {}), self.now))
        return self._answer("POST", url, body)

    def search(self):
        return Search(self, clock=self.clock, sleep=self.sleep)


class SearchPolitenessTests(unittest.TestCase):
    def test_robots_first_then_the_page_load_then_one_request_a_name_declared_and_spaced(self):
        web = FakeWeb({"Moonlake": [record("Moonlake AI Inc")]})
        s = web.search()
        rows = s.find("Moonlake")
        self.assertEqual([r["Employer"] for r in rows], ["Moonlake AI Inc"])
        self.assertEqual(rows[0]["SUM(Number of Hiring Sites)"], 1)
        paths = [u.split(HOST, 1)[1].split("?")[0] for _, u, _, _ in web.sent]
        self.assertEqual(paths[0], "/robots.txt")
        self.assertEqual(len(web.sent), 6)  # robots, view, start, bootstrap, date filter, the search
        self.assertTrue(paths[-1].endswith("categorical-quick-filter-pattern"))
        s.find("Other")
        self.assertEqual(len(web.sent), 7)  # the session is reused: one request per further name
        for _, url, headers, _ in web.sent:
            self.assertTrue(url.startswith(f"https://{HOST}/"))
            self.assertEqual(headers["User-Agent"], USER_AGENT)
            self.assertNotIn("Cookie", headers)
            self.assertFalse(any(k.lower().startswith("sec-") for k in headers))
        times = [at for *_, at in web.sent]
        self.assertTrue(all(b - a >= REQUEST_GAP_S for a, b in zip(times, times[1:])), times)

    def test_a_429_ends_it_and_nothing_more_is_sent(self):
        web = FakeWeb({"A": [record("A Inc")]}, refuse_at=5)
        s = web.search()
        with self.assertRaises(Refused) as cm:
            s.find("A")
        self.assertEqual(cm.exception.why, "HTTP 429")
        sent = len(web.sent)
        with self.assertRaises(Refused):
            s.find("B")
        self.assertEqual(len(web.sent), sent)

    def test_a_403_a_server_error_a_challenge_and_no_answer_each_refuse(self):
        for refusal, why in ((403, "HTTP 403"), (503, "HTTP 503"), ("timeout", "no answer (timeout)")):
            with self.subTest(refusal=refusal):
                with self.assertRaises(Refused) as cm:
                    FakeWeb(refuse_at=2, refusal=refusal).search().find("A")
                self.assertEqual(cm.exception.why, why)
        challenge = Response(200, "x", b"<html><title>Just a moment...</title></html>", {})
        with self.assertRaises(Refused) as cm:
            FakeWeb({"A": challenge}).search().find("A")
        self.assertEqual(cm.exception.why, "a challenge page")

    def test_robots_txt_that_says_no_sends_nothing_else(self):
        web = FakeWeb(robots=(200, "User-agent: *\nDisallow: /views/\n"))
        with self.assertRaises(Disallowed):
            web.search().find("A")
        self.assertEqual(len(web.sent), 1)

    def test_an_answer_knock_cannot_read_ends_it_too(self):
        broken = {"vqlCmdResponse": {"layoutStatus": {"zones": {"7": {"worksheet": "Employer List", "presModelHolder": {
            "visual": {"vizData": {"paneColumnsData": {"vizDataColumns": [{"fn": "x", "fieldCaption": "Employer"}],
                                                       "paneColumnsList": [{"vizPaneColumns": []}]}}}}}}}}}
        web = FakeWeb({"A": Response(200, "x", json.dumps(broken).encode(), {})})
        with self.assertRaises(Refused) as cm:
            web.search().find("A")
        self.assertEqual(cm.exception.why, "the dashboard answered in a form Knock cannot read")

    def test_a_null_value_segment_adds_nothing(self):
        answer = tableau_answer([record("Acme Inc")], seg=1)
        answer["vqlCmdResponse"]["dataDictionary"]["dataSegments"]["2"] = None
        web = FakeWeb({"A": Response(200, "x", json.dumps(answer).encode(), {})})
        self.assertEqual([r["Employer"] for r in web.search().find("A")], ["Acme Inc"])

    def test_a_list_drawn_as_an_image_is_too_many(self):
        self.assertEqual(FakeWeb({"Apple": TOO_MANY}).search().find("Apple"), TOO_MANY)


class MatchTests(unittest.TestCase):
    def test_the_name_searched(self):
        for name, q in (("Moonlake AI", "Moonlake AI"), ("Acme, Inc.", "Acme"), ("Exa.ai", "Exa"),
                        ("Newco (formerly Oldco)", "Newco"), ("Bigco LLC", "Bigco"), ("Study.com", "Study.com")):
            self.assertEqual(match.query_for(name), q, name)

    def test_one_open_employer_is_enrolled_with_its_record(self):
        v = match.judge("Moonlake AI", [record("MoonLake Immunotherapeutics US. Inc", enrolled="11/12/2026"),
                                        record("Moonlake AI Inc")])
        self.assertEqual((v.result, v.detail), ("enrolled", "Moonlake AI Inc, enrolled 1/21/2026, hiring in CA"))
        self.assertEqual(v.record["Employer"], "Moonlake AI Inc")

    def test_a_dba_and_spacing_count(self):
        self.assertEqual(match.judge("ElevenLabs", [record("Eleven Labs Inc")]).result, "enrolled")
        self.assertEqual(match.judge("Acme", [record("Holdco 7 LLC", dba="Acme")]).result, "enrolled")

    def test_only_closed_accounts_is_not_enrolled(self):
        v = match.judge("Acme", [record("Acme Inc", status="Terminated", terminated="3/1/2024")])
        self.assertEqual((v.result, v.detail), ("not_enrolled", "Only closed accounts: Acme Inc, account closed "
                                                                "3/1/2024, hiring in CA"))

    def test_unclear_stores_nothing_to_decide_on(self):
        cases = {
            "no record": [],
            "only a longer name": [record("Acme Robotics Holdings Pharma Inc")],
            "two employers": [record("Acme Inc"), record("Acme Corporation of Texas LLC", dba="Acme")],
            "too many": TOO_MANY,
        }
        for label, rows in cases.items():
            with self.subTest(label):
                v = match.judge("Acme", rows)
                self.assertEqual(v.result, "unclear")
                self.assertIsNone(v.record)
        self.assertEqual(match.judge("Acme", []).detail, "No record under that name. Its legal name may differ.")
        self.assertEqual(match.judge("Acme", cases["two employers"]).detail,
                         "Open records of 2 employers match: Acme Corporation of Texas LLC; Acme Inc.")


class FakeFinder:
    """`find` answers from `answers` (name to rows); raises Refused on the n-th call when `refuse_at` is set."""

    def __init__(self, answers=None, refuse_at=None):
        self.answers, self.refuse_at, self.asked = answers or {}, refuse_at, []

    def find(self, name):
        self.asked.append(name)
        if self.refuse_at is not None and len(self.asked) == self.refuse_at:
            raise Refused("HTTP 429")
        return self.answers.get(name, [])


class RunCase(ApplyTodayCase):
    def setUp(self):
        super().setUp()
        self.slept = []
        self.opened = 0

    def factory(self, finder):
        def make():
            self.opened += 1
            return finder
        return make

    def go(self, finder, now=NOW, **kw):
        return everify_run.run(self.conn, self.factory(finder), clock=lambda: now, sleep=self.slept.append, **kw)

    def lookups(self):
        return [tuple(r) for r in self.conn.execute(
            "SELECT company_id, query, result FROM everify_lookup ORDER BY looked_at, company_id")]

    def facts(self, cid):
        return [dict(r) for r in self.conn.execute(
            "SELECT value, confidence, locked, source_kind, source_ref, quote, observed_on FROM evidence "
            "WHERE company_id = ? AND fact = 'everify'", (cid,))]


class WhoIsDueTests(RunCase):
    def test_apply_today_in_order_then_applied_companies_newest_first_each_once(self):
        big = self.company("Bigco", size=5000)
        small = self.company("Smallco", size=40)
        self.at(small, H5)
        self.at(big, H20)
        self.at(big, H5, "Backend Engineer")
        old_app, new_app = self.company("Oldapp", size=40), self.company("Newapp", size=40)
        for co, when, key in ((old_app, "2026-10-01T12:00:00Z", "k1"), (new_app, "2026-10-20T12:00:00Z", "k2")):
            self.apply(self.job(co, posted="2026-09-30"), co, when, key)
        self.assertEqual(everify_run.due(self.conn, NOW),
                         [(big, "Bigco"), (small, "Smallco"), (new_app, "Newapp"), (old_app, "Oldapp")])

    def test_a_company_with_a_fact_or_an_earlier_lookup_is_never_due(self):
        known = self.company("Knownco", size=40, everify=True)
        looked = self.company("Lookedco", size=40)
        fresh = self.company("Freshco", size=40)
        for co in (known, looked, fresh):
            self.at(co, H5)
        self.conn.execute("INSERT INTO everify_lookup(company_id, looked_at, query, result) "
                          "VALUES (?, '2026-11-01T12:00:00Z', 'Lookedco', 'unclear')", (looked,))
        self.assertEqual(everify_run.due(self.conn, NOW), [(fresh, "Freshco")])


class LimitsTests(RunCase):
    def test_at_most_twenty_a_new_york_day_with_a_gap_between_lookups(self):
        cos = [self.company(f"Co{i:02d}", size=40) for i in range(25)]
        for co in cos:
            self.at(co, H5)
        finder = FakeFinder()
        report = self.go(finder)
        self.assertEqual(everify_run.DAY_CAP, 20)
        self.assertEqual((len(finder.asked), len(report.looked), report.waiting), (20, 20, 5))
        self.assertEqual(self.slept, [everify_run.LOOKUP_GAP_S] * 19)  # between lookups, never before the first
        self.assertGreaterEqual(everify_run.LOOKUP_GAP_S, 30)
        # Later the same New York day (03:00 UTC next day is still 22:00 in New York): nothing is asked.
        again = FakeFinder()
        report = self.go(again, now="2026-11-04T03:00:00Z")
        self.assertEqual((again.asked, self.opened), ([], 1))
        self.assertIn("20 lookups already made today", report.skipped)
        # The next New York day the rest go.
        nxt = FakeFinder()
        self.go(nxt, now="2026-11-04T06:00:00Z")
        self.assertEqual(len(nxt.asked), 5)

    def test_a_run_never_raises_the_day_cap(self):
        for i in range(25):
            self.at(self.company(f"Co{i:02d}", size=40), H5)
        finder = FakeFinder()
        self.go(finder, cap=500)
        self.assertEqual(len(finder.asked), 20)

    def test_two_companies_of_one_name_share_one_request(self):
        a, b = self.company("Mayo Clinic", size=40), self.company("Mayo Clinic", size=40)
        self.at(a, H5)
        self.at(b, H20)
        finder = FakeFinder({"Mayo Clinic": [record("Mayo Clinic")]})
        self.go(finder)
        self.assertEqual((finder.asked, self.slept), (["Mayo Clinic"], []))
        self.assertEqual([x[2] for x in self.lookups()], ["enrolled", "enrolled"])

    def test_nothing_due_opens_no_session(self):
        self.go(FakeFinder())
        self.assertEqual(self.opened, 0)


class RefusalTests(RunCase):
    def test_a_refusal_stops_the_day_and_stores_nothing_for_that_company(self):
        a, b, c = (self.company(n, size=40) for n in ("Aco", "Bco", "Cco"))
        for co, when in ((a, H5), (b, H20), (c, "2026-11-02T08:00:00Z")):
            self.at(co, when)
        report = self.go(FakeFinder(refuse_at=2))
        self.assertEqual(report.stopped, "HTTP 429")
        self.assertEqual([x[0] for x in self.lookups()], [a])
        self.assertEqual(self.conn.execute("SELECT day, why FROM everify_stop").fetchall()[0][:], ("2026-11-03", "HTTP 429"))
        # The rest of the day nothing is asked, and no session is opened.
        later = FakeFinder()
        report = self.go(later, now="2026-11-03T22:00:00Z")
        self.assertEqual((later.asked, self.opened), ([], 1))
        self.assertIn("refused Knock earlier today", report.skipped)
        # The next day the refused company is due again and asked.
        nxt = FakeFinder()
        self.go(nxt, now="2026-11-04T06:00:00Z")
        self.assertEqual(nxt.asked, ["Bco", "Cco"])

    def test_the_real_search_refusing_stops_the_day_too(self):
        co = self.company("Aco", size=40)
        self.at(co, H5)
        web = FakeWeb(refuse_at=3, refusal=403)
        report = everify_run.run(self.conn, web.search, clock=lambda: NOW, sleep=self.slept.append)
        self.assertEqual((report.stopped, self.lookups()), ("HTTP 403", []))
        self.assertEqual(len(web.sent), 3)  # robots, the view, and the refused start: nothing after


class StoredOnceTests(RunCase):
    def test_a_clear_answer_is_one_fact_with_its_source_and_date_and_is_never_asked_again(self):
        co = self.company("Moonlake AI", size=40)
        self.at(co, H5)
        finder = FakeFinder({"Moonlake AI": [record("Moonlake AI Inc")]})
        self.go(finder)
        self.assertEqual(self.facts(co), [{
            "value": "enrolled", "confidence": "estimate", "locked": 0, "source_kind": "everify", "source_ref": PAGE,
            "quote": "Searched 'Moonlake AI': Moonlake AI Inc, enrolled 1/21/2026, hiring in CA",
            "observed_on": "2026-11-03"}])
        self.assertEqual(self.lookups(), [(co, "Moonlake AI", "enrolled")])
        again = FakeFinder({"Moonlake AI": [record("Moonlake AI Inc")]})
        self.go(again, now="2026-11-05T14:00:00Z")
        self.assertEqual((again.asked, len(self.facts(co))), ([], 1))

    def test_an_unclear_answer_is_a_lookup_and_no_fact_and_is_never_asked_again(self):
        co = self.company("Acme", size=40)
        self.at(co, H5)
        self.go(FakeFinder())
        self.assertEqual((self.lookups(), self.facts(co)), ([(co, "Acme", "unclear")], []))
        again = FakeFinder()
        self.go(again, now="2026-11-05T14:00:00Z")
        self.assertEqual(again.asked, [])
        self.assertIsNone(self.read().rows[0].everify)  # the row keeps its Check E-Verify link


class ReRankTests(RunCase):
    def test_a_new_fact_moves_the_row_up_with_its_fact(self):
        plain = self.company("Plainco", size=40)
        verify = self.company("Verifyco", size=40)
        p = self.at(plain, H5)
        v = self.at(verify, H20)  # older, so below Plainco while neither is known
        self.assertEqual([r.posting_id for r in self.read().rows], [p, v])
        self.go(FakeFinder({"Verifyco": [record("Verifyco Inc")]}))
        rows = self.read().rows
        self.assertEqual([(r.posting_id, r.rank, r.fact, r.everify) for r in rows], [
            (v, "everify", "E-Verify enrolled", "enrolled"), (p, "other", "40 people", None)])

    def test_his_own_answer_is_locked_wins_re_ranks_and_is_stored_once(self):
        co = self.company("Handco", size=40)
        other = self.company("Otherco", size=40)
        o = self.at(other, H5)
        h = self.at(co, H20)
        self.assertTrue(record_hand(self.conn, co, "enrolled", NOW))
        self.assertFalse(record_hand(self.conn, co, "enrolled", NOW))
        facts = self.facts(co)
        self.assertEqual(len(facts), 1)
        self.assertEqual((facts[0]["value"], facts[0]["confidence"], facts[0]["locked"], facts[0]["source_kind"],
                          facts[0]["source_ref"], facts[0]["observed_on"]),
                         ("enrolled", "confirmed", 1, "hand", PAGE, "2026-11-03"))
        self.assertEqual([r.posting_id for r in self.read().rows], [h, o])
        self.assertEqual(everify_run.due(self.conn, NOW), [(other, "Otherco")])
        # Not enrolled after all: a new hand row, the newest wins, and the row drops back.
        self.assertTrue(record_hand(self.conn, co, "not_enrolled", NOW))
        rows = self.read().rows
        self.assertEqual([(r.posting_id, r.everify) for r in rows], [(o, None), (h, "not_enrolled")])


if __name__ == "__main__":
    unittest.main()
