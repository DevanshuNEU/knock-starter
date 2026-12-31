"""Matching a mock folder to Knock companies (#349). Only companies with people count, keys under 4 letters never
match, a merged duplicate matches its survivor, and the brief's company name wins over the folder name."""
import unittest

from outreach.interviews.folders import MockCompany
from outreach.interviews.match import NameIndex, match_mock
from tests import apiseed as seed
from tests.interviewseed import staffed
from tests.storetest import fresh_store


def _mock(slug: str, name: str | None = None) -> MockCompany:
    return MockCompany(slug, name or slug, None)


class MatchTest(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_store()
        self.addCleanup(self.conn.close)

    def match(self, mock: MockCompany):
        return match_mock(self.conn, mock, NameIndex(self.conn))

    def test_exact_name_matches_one(self):
        cid = staffed(self.conn, "Corvia")
        staffed(self.conn, "Corvia Labs Group")  # a longer name is not the same key
        m = self.match(_mock("corvia"))
        self.assertEqual((m.kind, m.candidates), ("one", [cid]))

    def test_empty_record_is_not_a_match(self):
        seed.company(self.conn, "Stanhope", status="candidate")
        m = self.match(_mock("stanhope"))
        self.assertEqual((m.kind, m.candidates), ("none", []))

    def test_two_matches_are_many(self):
        a = staffed(self.conn, "Sunbury")
        b = staffed(self.conn, "Sunbury, Inc.")
        m = self.match(_mock("sunbury"))
        self.assertEqual((m.kind, m.candidates), ("many", [a, b]))

    def test_short_key_never_matches(self):
        staffed(self.conn, "GM")
        self.assertEqual(self.match(_mock("gm")).kind, "none")

    def test_no_match_is_none(self):
        staffed(self.conn, "Corvia")
        self.assertEqual(self.match(_mock("akraya")).kind, "none")

    def test_merged_company_matches_its_survivor(self):
        survivor = staffed(self.conn, "Hyperion Labs")
        seed.company(self.conn, "Hyperion", status="removed", merged_into=survivor)
        m = self.match(_mock("hyperion"))
        self.assertEqual((m.kind, m.candidates), ("one", [survivor]))

    def test_people_on_a_merged_duplicate_count_for_the_survivor(self):
        survivor = seed.company(self.conn, "ClinicNote", status="working")
        dup = seed.company(self.conn, "Clinic Note", status="removed", merged_into=survivor)
        seed.person(self.conn, dup, name="Contact 1")
        self.assertEqual(self.match(_mock("clinicnote")).candidates, [survivor])

    def test_brief_name_wins_over_folder_name(self):
        staffed(self.conn, "Aarhus")  # an unrelated company that only shares the folder name
        right = staffed(self.conn, "Aarhus AI")
        m = self.match(_mock("aarhus", "Aarhus AI"))
        self.assertEqual((m.kind, m.candidates), ("one", [right]))

    def test_alias_name_matches(self):
        cid = staffed(self.conn, "Retold")
        seed.alias(self.conn, cid, "Retold AI", source="name")
        self.assertEqual(self.match(_mock("retold-ai", "Retold AI")).candidates, [cid])

    def test_removed_company_is_not_a_candidate(self):
        staffed(self.conn, "Cheldon", status="removed")
        self.assertEqual(self.match(_mock("cheldon")).kind, "none")


if __name__ == "__main__":
    unittest.main()
