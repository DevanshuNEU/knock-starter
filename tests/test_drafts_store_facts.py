"""The checks' shared facts (`checks.StoreFacts`): read once and used for many drafts, they give every draft the same
checks as reading the store again for each one, and the fast near-copy check answers exactly what difflib does."""
import difflib
import random
import re
import unittest

from outreach.drafting import sameness
from outreach.drafting.sameness import core
from outreach.drafts import checks
from outreach.drafts.checks import StoreFacts, common_length, draft_input, run_checks
from tests import apiseed as seed
from tests.storetest import fresh_store
from tests.test_drafts_checks import BODY, NOW, SIGNATURE, SUBJECT

BANNED = [("no", re.compile("zzz-never"))]
WORDS = ("the team role queue runner graph index model agent review tests search data new grad backend email call "
         "question week project code repo tool names first line build ship small plain").split()


def text(rng: random.Random, n: int) -> str:
    return " ".join(rng.choice(WORDS) for _ in range(n))


def varied(rng: random.Random, base: str) -> str:
    """`base` with some of its words changed: from a near copy to a different email."""
    share = rng.choice((0.02, 0.1, 0.2, 0.35, 0.6, 1.0))
    return " ".join(rng.choice(WORDS) if rng.random() < share else w for w in base.split())


class CommonLengthTest(unittest.TestCase):
    def test_it_is_the_longest_common_subsequence(self):
        def slow(a: str, b: str) -> int:
            row = [0] * (len(b) + 1)
            for ca in a:
                diagonal = 0
                for j, cb in enumerate(b, 1):
                    diagonal, row[j] = row[j], diagonal + 1 if ca == cb else max(row[j], row[j - 1])
            return row[-1]

        rng = random.Random(7)
        pairs = [("", ""), ("", "abc"), ("abc", ""), ("abc", "abc"), ("abc", "xyz"), ("aaaa", "aa"), ("ab" * 90, "ba" * 80)]
        pairs += [("".join(rng.choices("abcde é", k=rng.randint(0, 90))),
                   "".join(rng.choices("abcde é", k=rng.randint(0, 90)))) for _ in range(150)]
        for a, b in pairs:
            with self.subTest(a=a, b=b):
                self.assertEqual(common_length(a, b), slow(a, b))

    def test_difflib_never_matches_more(self):
        """The bound's proof in practice: skipping on it can never miss a pair difflib would call similar."""
        rng = random.Random(8)
        for _ in range(60):
            a = text(rng, 60)
            b = varied(rng, a)
            matched = sum(m.size for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
            self.assertLessEqual(matched, common_length(a, b))


class StoreFactsTest(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_store()
        self.addCleanup(self.conn.close)
        rng = random.Random(9)
        self.mids = []
        merged = seed.company(self.conn, "Acme West", status="working")
        acme, other = seed.company(self.conn, "Acme", status="working"), seed.company(self.conn, "Other", status="working")
        self.conn.execute("UPDATE company SET merged_into = ?, status = 'removed', remove_reason = 'merged' "
                          "WHERE company_id = ?", (acme, merged))
        base = text(rng, 70)
        for n in range(24):
            company = (acme, merged, other)[n % 3]
            person = seed.person(self.conn, company, f"Person {n}", email=f"p{n}@acme.example")
            body = BODY if n in (3, 9) else f"Hi P,\n\n{varied(rng, base)}. {text(rng, 8)}.\n\nThanks,\n{SIGNATURE}"
            self.mids.append(seed.message(self.conn, seed.touch(self.conn, person), 0,
                                          subject=SUBJECT if n % 5 == 0 else f"role {n}", body=body))

    def fresh(self, mid: int) -> list:
        return run_checks(self.conn, draft_input(self.conn, mid, now=NOW), banned=BANNED, now=NOW)

    def test_shared_facts_give_the_same_checks_as_reading_again(self):
        facts = StoreFacts(self.conn)
        severities = set()
        for mid in self.mids:
            with self.subTest(mid=mid):
                shared = run_checks(self.conn, draft_input(self.conn, mid, now=NOW), banned=BANNED, now=NOW, facts=facts)
                self.assertEqual(shared, self.fresh(mid))
                severities |= {(c["code"], c["severity"]) for c in shared}
        for case in (("near_identical", "block"), ("near_identical", "pass"), ("subject_reused", "warn"),
                     ("reused_sentence", "pass"), ("same_opening", "warn")):
            self.assertIn(case, severities)

    def test_near_copies_are_the_ones_difflib_names(self):
        """Against the plain loop over difflib the check used before: the same block, the same percent, the same person."""
        rows = {r["message_id"]: r for r in self.conn.execute(
            "SELECT m.message_id, m.body, p.person_id, p.name, coalesce(c.merged_into, c.company_id) AS company FROM message m "
            "JOIN touch t ON t.touch_id = m.touch_id JOIN person p ON p.person_id = t.person_id "
            "JOIN company c ON c.company_id = p.company_id ORDER BY m.message_id")}
        for mid in self.mids:
            mine, best, best_ratio = rows[mid], None, 0.0
            matcher = difflib.SequenceMatcher(None, "", core(mine["body"]).lower(), autojunk=False)
            for row in rows.values():
                if row["company"] != mine["company"] or row["person_id"] == mine["person_id"]:
                    continue
                matcher.set_seq1(core(row["body"]).lower())
                if matcher.ratio() >= checks.SIMILAR and matcher.ratio() > best_ratio:
                    best, best_ratio = row, matcher.ratio()
            got = next(c for c in self.fresh(mid) if c["code"] == "near_identical")
            with self.subTest(mid=mid):
                self.assertEqual(got["severity"], "pass" if best is None else "block")
                if best is not None:
                    self.assertEqual(got["fix"]["otherMessageId"], best["message_id"])
                    self.assertIn(f"{round(best_ratio * 100)}% like the email to {best['name']} ", got["detail"])


class SamenessIndexTest(unittest.TestCase):
    def test_the_index_counts_the_other_emails_only(self):
        rng = random.Random(10)
        lines = [f"{text(rng, 7)}." for _ in range(12)]
        rows = [(n, "Hi P,\n\n" + " ".join(rng.sample(lines, 4))) for n in range(130)]
        index = sameness.Index(rows)
        for mid, body in [*rows, (None, rows[0][1]), (999, "Nothing alike here at all, a new line.")]:
            others = [b for m, b in rows if m != mid]
            counts = {s: sum(s in sameness.sentences(o) for o in others) for s in sameness.sentences(body)}
            same = sum(sameness.first_sentence(o).split()[:4] == sameness.first_sentence(body).split()[:4]
                       for o in others[:100])
            with self.subTest(mid=mid):
                got = index.reused(body, exclude=mid)
                self.assertEqual(dict(got), {s: n for s, n in counts.items() if n >= 3})
                self.assertEqual([n for _, n in got], sorted((n for _, n in got), reverse=True))
                self.assertEqual(index.opening_count(body, exclude=mid), same)


if __name__ == "__main__":
    unittest.main()
