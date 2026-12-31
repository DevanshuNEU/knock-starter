"""Years asked and entry wording (issue #4, Task 9)."""
import time
import unittest

from outreach.rules.config import load_config
from outreach.rules.years import YearsAsked, entry_wording, read_years, years_asked

EN = chr(0x2013)  # an en dash, built from its code point so this file has no literal one
RQ = chr(0x2019)  # a curly apostrophe

CASES = [  # (body, years)
    ("Bachelor's degree or 4 years of equivalent experience.", None),
    ("We were founded 5 years ago, our engineering team now ships to 2,000 customers.", None),
    ("You have 2+ years of professional software engineering experience.", 2),
    ("3+ years of experience building backend systems in production.", 3),
    ("5+ years of experience with distributed systems.", 5),
    ("1-3 years of professional experience.", 1),
    ("BS in Computer Science or equivalent practical experience. 2+ years of experience with data pipelines.", 2),
    ("Our customers have trusted us for 10 years.", None),
    ("5+ years of server-side experience. 1+ years of professional experience with data work.", 5),
    ("BS or MS in Computer Science and 5+ years of professional experience.", 5),
    ("1" + EN + "3 years of professional experience.", 1),
    ("2+ years of experience with data pipelines. 5+ years of experience with payments is a plus.", 2),
    ("", None),
]

MORE_CASES = [  # (body, years)
    ("1 to 3 years of professional experience.", 1),
    ("1 " + EN + " 3 years of professional experience.", 1),
    ("3-5+ years of software engineering experience.", 3),
    ("2 or more years of industry experience.", 2),
    ("3 or 4 years of professional experience.", 3),
    ("0-2 years of experience.", 0),
    ("4 yrs of experience in backend work.", 4),
    ("35 years of experience.", None),  # above 30: not a requirement anyone means
    ("30 years of experience.", 30),
    ("2.5 years of experience.", None),  # a decimal is not read as its last digit
    ("100 years of experience.", None),
    ("4 years of relevant experience in lieu of a degree.", None),
    ("A degree, or 4+ years of professional experience.", None),
    ("5+ years of professional experience, with a degree in CS or equivalent experience.", 5),
    ("We have been in business for 15 years and our engineering team is growing.", None),
    ("A 10 year history of engineering excellence.", None),
    ("Experience with Python is ideally 3+ years of professional work.", None),
    ("We have 5 years of runway in the bank, so we can keep hiring slowly and with care through 2028, and we love "
     "experience design.", None),  # the experience word is too far away
    ("Fun team. 3+ years of experience.\nBenefits include 401k.", 3),
    ("- 4+ years of experience with web apps", 4),
]

# Review fix round 1 (rulings R10 and R11)
FIX_CASES = [  # (body, years)
    # R10: the company's own years, in the company's voice, are not a requirement
    ("Our founding team has 20+ years of industry experience. You have 2+ years of experience with data pipelines.", 2),
    ("Our founders bring 15 years of experience building developer tools. 1+ years of professional experience.", 1),
    ("For over 10 years, we have helped engineering teams ship faster.", None),
    ("You will join a team with 20 years of combined experience; you have 2+ years of experience.", 2),
    # control: both voices in one sentence, each number takes the voice of its own clause
    ("Our founding team has 20+ years of industry experience, and you have 2+ years of experience with data work.", 2),
    # control: candidate voice in its clause keeps the number even after company voice
    ("We have high standards, and candidates must have 5+ years of professional experience.", 5),
    # company voice after the number does not touch it
    ("3+ years of experience leading a team with strong opinions.", 3),
    ("5+ years of combined professional experience in backend and data work.", 5),
    # round 2: company words that do not own the years leave a requirement standing
    ("Our company is hiring a Staff Engineer with 8+ years of experience.", 8),
    ("Our team is looking for engineers with 5+ years of experience.", 5),
    ("Our team needs someone with 5+ years of experience in backend work.", 5),
    ("We have openings for engineers with 5+ years of experience.", 5),
    ("We have a small team and want 5+ years of experience with data work.", 5),
    ("We have high standards: 5+ years of professional experience.", 5),
    ("Our team has openings for engineers with 5+ years of experience.", 5),  # voice too far from the number
    # round 2: the company owning the years, close before the number
    ("Our team has a combined 50 years of experience. You have 3+ years of experience.", 3),
    ("We have been building for 10 years. 2+ years of professional experience.", 2),
    ("Our founders" + RQ + " team collectively bring 25 years of industry experience. 1+ years of experience.", 1),
    ("We" + RQ + "ve been building developer tools for 12 years. 2+ years of experience.", 2),
    ("You" + RQ + "ve worked for over 4 years in professional software roles.", 4),  # candidate voice, curly
    # ranges with "and" count their low end only after "between"
    ("Between 2 and 5 years of experience.", 2),
    ("between 1 and 3 years of professional experience.", 1),
    ("Python 3 and 5+ years of experience.", 5),
    # R11: a preference rules out only its own clause
    ("3+ years of professional experience (5+ preferred).", 3),
    ("3+ years of experience with data work, Python preferred.", 3),
    ("3+ years of professional experience, but 5+ years of industry experience preferred.", 3),
    ("2+ years of experience with data pipelines. 5+ years of experience with payments is a plus.", 2),
    # a preference marker that opens the sentence covers all of it
    ("Ideally, you have 5+ years of professional experience.", None),
    ("Nice to have: 5+ years of experience with payments.", None),
]

# An age is not experience (2026-12-23): "Are 18 years of age or older" read as 18 years asked and hid Amazon's early
# career jobs. The first block is the wording of stored postings.
AGE_CASES = [  # (body, years)
    ("Are 18 years of age or older<br/>- Experience with at least one general-purpose programming language such as "
     "Java, Python, C++, C#, Go, Rust, or TypeScript<br/>- Experience with data structure implementation", None),
    ("Are 18 years of age or older<br/>- Bachelor's degree or equivalent<br/>- Experience with at least one "
     "general-purpose programming language", None),
    ("Computer science or related fields - Must be 18 years of age or older, with software experience.", None),
    ("Experience in Unix and Linux environments are 18 years of age or older, with experience in Java.", None),
    ("Young of age group 22 to 29 year knowledge and experience of software.", None),
    # close variants
    ("Must be 18 years or older and have experience with software.", None),
    ("You must be at least 18 years old with customer experience.", None),
    ("Must be 21+ years of age with professional experience.", None),
    ("Must be at least 18 years of age; experience with Go.", None),
    ("Applicants must be 18+ years old and have industry experience.", None),
    ("Must be at least 18 years and have professional experience.", None),
    ("Candidates must be a minimum of 18 years to apply, no experience needed.", None),
    ("Minimum age of 18 years, some work experience.", None),
    ("Minimum age: 18 years. Experience is a plus.", None),
    ("Aged 18 years and over, with engineering experience.", None),
    ("18 years or above, with engineering experience.", None),
    ("18 yrs. of age or older, with engineering experience.", None),
    ("A master" + RQ + "s degree, 18 years of age and professional experience.", None),
    # the age goes, the ask stays
    ("Must be 18 years of age or older. 2+ years of professional experience.", 2),
    ("Must be 18 years of age or older with 5+ years of professional experience.", 5),
    ("5+ years of professional experience, must be 21 years or older.", 5),
    # a real ask still counts, whatever its number
    ("18 years of experience in software engineering.", 18),
    ("18+ years of professional experience.", 18),
    ("Must have at least 18 years of experience.", 18),
    ("Must be an engineer with 18 years of professional experience.", 18),
    ("Experience must be at least 5 years in professional software work.", 5),
    ("5 years or above of software experience.", 5),
    ("Requires 21 years or more of engineering experience.", 21),
    ("Must be at least 16 years of professional experience.", 16),
    ("3+ years of experience with age verification software.", 3),
]

# The years of the company or of a colleague (2026-12-23), from stored postings that lost their level to them.
COMPANY_YEARS_CASES = [  # (body, years)
    ("Tapestry Solutions, A Boeing Company, brings over 30 years of industry experience designing, implementing, "
     "training, and supporting software.", None),
    ("Intrepid, an SPA Company, brings more than 20 years of experience supporting the Department of Defense.", None),
    ("We are one of the fastest-growing, privately-owned companies in America, celebrating over 30 years of "
     "experience as design-build experts.", None),
    ("Building on more than 30 years of investing experience, Point72 seeks to deliver superior returns.", None),
    ("Cadence is a pivotal leader in electronic design, building upon more than 30 years of computational software "
     "expertise.", None),
    ("With over 30 years of industry experience, 4,000+ customers and more than one million users, we lead.", None),
    ("With over 25 years of aerospace and defense engineering expertise, our commitment to delivery stands.", None),
    ("With more than 20 years of technical experience and headquartered in Northern VA, LTC" + RQ + "s vision is "
     "clear.", None),
    ("Garda is an alternative investment firm with over 22 years of experience deploying strategies.", None),
    ("Join NVIDIA, a company with over 25 years of experience advancing visual technology.", None),
    ("Despite 30+ years of combined AI experience on the founding team, we know today" + RQ + "s landscape moves.",
     None),
    ("Here we are 25 years later, having pioneered an industry.", None),
    ("Learn from senior engineers with over 15 years of experience in mission-critical system protection.", None),
    ("You won't do it alone, you" + RQ + "ll work alongside distinguished engineers from the front lines of the "
     "space industry with 20+ years of flight software experience.", None),
    ("He has founded three companies and has 20 years of experience across engineering.", None),
    ("He has over 10 years of SaaS software experience.", None),
    ("Analysts will spend the first 3 years of their career in rotations gaining experience.", None),
    ("Kraken has spent the last 15 years building one of the most modern financial infrastructures.", None),
    ("We believe the next 5 years of software engineering will look different.", None),
    ("We spent 3 years building the foundational technology to crack this.", None),
    ("Skills written by our in-house practitioners, who average 14+ years of experience.", None),
    # real asks in the same words
    ("You bring over 5 years of professional experience.", 5),
    ("The ideal candidate brings more than 5 years of professional experience.", 5),
    ("With over 5 years of professional experience, you will lead the backend.", 5),
    ("With more than 5 years of professional experience in backend work.", 5),
    ("We are looking for an engineer with over 5 years of professional experience.", 5),
    ("Typically has more than 4 years of work experience.", 4),
    ("Bachelor's degree, alongside at least 7 years of experience in Azure engineering.", 7),
    ("5+ years of experience, and you will learn from senior engineers.", 5),
    ("8+ years of combined infrastructure and data engineering experience.", 8),
]


# Years that are not asked of him, second pass (2026-12-23): each first block is the wording of open postings.
STAND_IN_CASES = [  # (body, years): years that replace a degree are for people without one
    ("Bachelor's Degree in Computer Science or related field; Or an Associate" + RQ + "s degree in Computer "
     "Science/Engineering or related field with 1 year of related experience; Or a high school diploma plus 4 years "
     "of experience.", 1),
    ("Bachelor's degree in Business, Engineering, Science, or related field.\nOR\nAssociate's degree and 2+ years of "
     "relevant work experience.\nOR\nHigh School Diploma or equivalent and 4+ years of relevant work experience.", 2),
    # with no other figure, one within his level stays: a degree holder is asked no more than that
    ("Bachelor's degree in computer science/engineering or related field; or an associate" + RQ + "s degree in "
     "computer science/engineering or related field with an additional 2 years of experience as described below.", 2),
    ("Bachelor's degree in Marketing or related degree, or\nIn lieu of degree 4 years of relevant experience", None),
    ("OR High School Diploma or equivalent and 3+ years of IT-relevant experience. 2+ years of any combination of "
     "academic or work experience with programming (e.g., Java, Python, etc.).", 2),
    ("Bachelor's Degree and a minimum 3 years of relevant full-time work experience or\nAssociate's Degree and a "
     "minimum 4 years of relevant full-time work experience or\nHigh School Diploma/GED and a minimum 5 years of "
     "relevant full-time work experience", 3),
    ("Bachelor" + RQ + "s degree and 2 years of professional experience, or a high school diploma and 6 years of "
     "professional experience.", 2),
    ("OR an Associate" + RQ + "s degree in Computer/Science/Engineering or related field with 7 years of experience.",
     None),
    ("In lieu of a degree: at least 3 years of relevant experience", None),
    ("In lieu of a degree, 10 years of directly related experience.", None),
    ("In lieu of education, 9 years of relevant experience.", None),
    ("in lieu of formal education, 10 years of related experience;", None),
    ("or in lieu of a degree 6+ years of relevant experience", None),
    ("Bachelor's degree in Computer Science or in lieu of a degree, at least 3 years of experience in application "
     "development\n2+ years of experience in software development", 2),
    # real asks in the same words
    ("Requires a Master's degree/experience in lieu of degree in Data Science or a closely related discipline, 15+ "
     "years of experience in Data Analysis", 15),
    ("High School Diploma/GED and a minimum 5 years of relevant full-time work experience", 5),
    ("High school diploma or GED and at least 7 years of related experience;", 7),
    ("Bachelor's degree or high school diploma and 5+ years of professional experience.", 5),
    ("Associate's degree with a 10+ years of related experience.", 10),
    ("Or a high school diploma. 10+ years of experience required.", 10),
    ("Or a high school diploma, and in every case 10+ years of experience.", 10),
    ("OR Bachelor's degree and 5+ years of software experience.", 5),
    ("High school diploma or bachelor's degree and 5+ years of software experience.", 5),
]

OTHERS_YEARS_CASES = [  # (body, years): a named company or person, a recency window, an upper limit
    ("Leidos has more than 30 years" + RQ + " experience of developing and running some of the largest government "
     "systems in the world.", None),
    ("Manu has over 15 years of experience in machine learning and AI, sold two prior companies.", None),
    ("Vidya (Software Engineer): studied Computer Science at UC Berkeley; spent 5 years at Ironclad as a Software "
     "Engineer and Engineering Manager;", None),
    ("Clay spent 18 years at Google, where he led software work.", None),
    ("This role is the fastest path to 3+ years of experience in 18 months.", None),
    ("Experience in development in the last 3 years, or experience in embedded development in C/C++", None),
    ("Minimum of 2 years of software engineering experience within the last 5 years. Demonstrated experience with "
     "Go.", 2),
    ("Up to 3/4 years of professional engineering experience since you finished studying.", 0),
    ("New grad through ~5-6 years of experience, with experience with ML research.", 0),
    ("18 months to 6 years building software, mostly on the back end", 0),
    # real asks in the same words
    ("10+ years of experience required.", 10),
    ("Typically has more than 4 years of work experience.", 4),
    ("Candidate has over 5 years of professional experience.", 5),
    ("The Candidate has more than 5 years of professional experience.", 5),
    ("Engineer has over 5 years of professional experience.", 5),
    ("Ideal Candidate has over 5 years of professional experience.", 5),
    ("Has more than 5 years of professional experience.", 5),
    ("Must have over 5 years of professional experience.", 5),
    ("You have over 5 years of professional experience.", 5),
    ("Someone who has over 5 years of professional experience.", 5),
    ("Spent 5+ years at Google or another large software company.", 5),
    ("You spent 5 years at Google scale building software.", 5),
    ("Have spent 5 years at Series B startups building software.", 5),
    ("You" + RQ + "ve spent 3+ years as software engineer.", 3),
    ("You have worked for the last 5 years in professional software teams.", 5),
    ("3/4 years of professional experience.", 4),
    ("Knowledge and skills developed through 7+ years of work experience in a related job.", 7),
]


class YearsAskedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = load_config()

    def test_cases(self):
        for body, years in CASES:
            with self.subTest(body=body):
                self.assertEqual(years_asked(body, self.cfg)[0], years)

    def test_more_cases(self):
        for body, years in MORE_CASES:
            with self.subTest(body=body):
                self.assertEqual(years_asked(body, self.cfg)[0], years)

    def test_review_fix_cases(self):
        for body, years in FIX_CASES:
            with self.subTest(body=body):
                self.assertEqual(years_asked(body, self.cfg)[0], years)

    def test_an_age_is_not_experience(self):
        for body, years in AGE_CASES:
            with self.subTest(body=body):
                self.assertEqual(years_asked(body, self.cfg)[0], years)

    def test_an_age_is_no_masters_figure(self):
        body = "MS and 18 years of age or older, with professional experience."
        self.assertEqual(read_years(body, self.cfg), YearsAsked(None, None, ""))

    def test_years_of_the_company_or_a_colleague_are_not_asked(self):
        for body, years in COMPANY_YEARS_CASES:
            with self.subTest(body=body):
                self.assertEqual(years_asked(body, self.cfg)[0], years)

    def test_years_that_replace_a_degree_are_not_asked(self):
        for body, years in STAND_IN_CASES:
            with self.subTest(body=body):
                self.assertEqual(years_asked(body, self.cfg)[0], years)

    def test_years_of_a_named_company_or_person_or_a_window_are_not_asked(self):
        for body, years in OTHERS_YEARS_CASES:
            with self.subTest(body=body):
                self.assertEqual(years_asked(body, self.cfg)[0], years)

    def test_quote_is_the_sentence(self):
        self.assertEqual(years_asked(CASES[2][0], self.cfg)[1], CASES[2][0])

    def test_quote_is_the_largest_requirement(self):
        body = CASES[8][0]
        self.assertEqual(years_asked(body, self.cfg), (5, "5+ years of server-side experience."))

    def test_no_number_is_none_and_empty(self):
        for body in ("", "We hire great engineers.", "Our customers have trusted us for 10 years."):
            with self.subTest(body=body):
                self.assertEqual(years_asked(body, self.cfg), (None, ""))

    def test_every_number_has_a_quote(self):
        for body, years in CASES + MORE_CASES + FIX_CASES:
            if years is None:
                continue
            with self.subTest(body=body):
                number, quote = years_asked(body, self.cfg)
                self.assertTrue(quote)
                self.assertIn(str(number), quote)

    def test_long_sentence_quote_is_cut(self):
        body = "We value " + "craft and care " * 60 + "and need 4+ years of professional experience " + "x " * 200
        number, quote = years_asked(body, self.cfg)
        self.assertEqual(number, 4)
        self.assertLessEqual(len(quote), 260)
        self.assertIn("4+ years", quote)

    def test_pathological_body_is_fast(self):
        bodies = [
            ("5 years " * 130_000) + "é" * 1000,  # one huge sentence, no experience word anywhere
            ("3 years experience. " * 50_000) + ("years graduat. " * 10_000),
            "1" * 1_000_000 + " years of experience",
            ("or 4 years founded ago " * 40_000),
            ("5 years of experience " * 50_000),  # one huge sentence with no comma, every number a requirement
            ("our team has 5 years of experience, you have 3 years (preferred) while " * 15_000),  # many clauses
            ("between " * 120_000) + "2 and 5 years",
            ("must be at least 18 years of age with experience " * 20_000),
            ("With over 18 years or older experience learn from " * 20_000),
            ("or high school diploma and 5 years of experience " * 20_000),
            ("in lieu of a degree 5 years of experience or " * 20_000),
            ("Leidos has over 5 years of experience in the last 5 years " * 20_000),
            ("or\n" * 100_000) + "high school diploma and 5 years of experience",
        ]
        for body in bodies:
            # CPU time, not wall time: scheduler wait on a loaded machine is not the code's cost.
            start = time.process_time()
            years_asked(body, self.cfg)
            entry_wording(body, self.cfg)
            self.assertLess(time.process_time() - start, 2.0)


class MasterAndTechnologyTest(unittest.TestCase):
    """Task 2 of #154: a master's figure, "up to N", "N and M" and a figure tied to one technology."""

    @classmethod
    def setUpClass(cls):
        cls.cfg = load_config()

    def read(self, body):
        r = read_years(body, self.cfg)
        return r.general, r.ms

    def test_ms_tier_gives_zero(self):
        self.assertEqual(self.read("BS and 2+ years of experience, or MS and 0+ years."), (2, 0))
        self.assertEqual(self.read("BS and 2 years of experience or MS and 0 years of experience."), (2, 0))

    def test_advanced_degree_one_year(self):
        body = "2 years of experience with software development, or 1 year with an advanced degree."
        self.assertEqual(self.read(body), (2, 1))

    def test_masters_degree_with_two_years(self):
        body = "Bachelor" + RQ + "s degree with 4 years of experience, or Master" + RQ + "s degree with 2 years."
        self.assertEqual(self.read(body), (4, 2))

    def test_masters_tier_is_not_a_general_figure(self):
        self.assertEqual(self.read("MS with 2 years of experience."), (None, 2))

    def test_degree_alternatives_are_not_a_tier(self):
        # "BS or MS ... and 5+ years" asks 5 years of everyone
        self.assertEqual(self.read("BS or MS in Computer Science and 5+ years of professional experience."), (5, None))
        self.assertEqual(self.read("A master" + RQ + "s degree is a plus. 3 years of experience."), (3, None))

    def test_masters_degree_or_years_is_no_tier(self):
        # a degree-or-years alternative reads like "A degree, or 4+ years": no requirement, and no master's figure
        for body in ("A Master" + RQ + "s degree or 4+ years of professional experience.",
                     "MS or 4 years of professional experience.",
                     "A Master" + RQ + "s degree, or 4+ years of professional experience."):
            with self.subTest(body=body):
                self.assertEqual(self.read(body), (None, None))

    def test_or_before_a_tier_whose_masters_word_follows_still_counts(self):
        self.assertEqual(self.read("BS and 2 years of experience, or MS and 0 years."), (2, 0))
        self.assertEqual(self.read("2 years of experience, or 1 year with a master" + RQ + "s degree."), (2, 1))

    def test_no_master_words_no_ms_figure(self):
        self.assertEqual(self.read("3+ years of professional experience."), (3, None))
        self.assertEqual(self.read("We cut latency to 10 ms with 3 years of experience."), (3, None))

    def test_years_asked_keeps_its_tuple_and_ignores_the_tier(self):
        body = "BS and 2+ years of experience, or MS and 0+ years."
        self.assertEqual(years_asked(body, self.cfg), (2, body))
        self.assertEqual(read_years(body, self.cfg), YearsAsked(2, 0, body))

    def test_up_to_five_years_is_zero(self):
        self.assertEqual(self.read("Up to 5 years of experience."), (0, None))
        self.assertEqual(self.read("You have up to 5 years of professional experience."), (0, None))

    def test_n_and_m_years_is_low_end(self):
        self.assertEqual(self.read("1 and 3 years of professional experience."), (1, None))
        self.assertEqual(self.read("Between 1 and 3 years of experience."), (1, None))
        self.assertEqual(self.read("Python 3 and 5+ years of experience."), (5, None))  # "3" is a version

    def test_years_with_one_technology_does_not_count(self):
        for body in (
            "3+ years of experience with Python.",
            "3+ years of Python experience.",
            "3+ years experience using React.",
            "3+ years of experience in Node.js, building services.",
        ):
            with self.subTest(body=body):
                self.assertEqual(self.read(body), (None, None))

    def test_years_with_several_technologies_still_count(self):
        # The ruling: tied only when the tail names exactly one technology (and the words before "experience" are
        # empty or technologies), so a list of them reads as a general requirement.
        for body, years in (
            ("4 years of professional experience with Node.js, AWS and Docker.", 4),
            ("You have 5+ years of experience in Java, Spring and AWS, ideally at a startup.", 5),
            ("3+ years of experience in Python or Go.", 3),
            ("3+ years experience using React and TypeScript.", 3),
            ("3+ years of Python experience with AWS and Docker.", 3),
        ):
            with self.subTest(body=body):
                self.assertEqual(self.read(body), (years, None))

    def test_years_of_general_work_with_a_technology_still_count(self):
        # words other than technologies before "experience" make it general work, whatever follows
        for body, years in (
            ("5+ years of software engineering experience with Python.", 5),
            ("3+ years of professional experience with Python.", 3),
        ):
            with self.subTest(body=body):
                self.assertEqual(self.read(body), (years, None))

    def test_years_of_professional_experience_counts(self):
        self.assertEqual(self.read("3+ years of professional experience."), (3, None))
        self.assertEqual(self.read("3+ years of professional software experience."), (3, None))

    def test_technology_figure_leaves_the_other_figure(self):
        self.assertEqual(self.read("5+ years of experience with Rust. 2+ years of professional experience."), (2, None))

    def test_a_long_run_of_technology_names_is_read_in_linear_time(self):
        # The old joiner backtracked: 24 names took 20 seconds. 40 names, single and double spaced, then a word that
        # is no technology (so the whole run is tried and given up), each read in under 50 ms.
        from outreach.rules.years import _Patterns
        p = _Patterns(self.cfg)
        names = ["python", "java", "go", "rust", "sql", "docker", "react", "kafka"]
        for gap in (" ", "  "):
            run = gap.join(names[i % len(names)] for i in range(40))
            for text in (run + gap + "building", run + " and " + gap + "building"):
                with self.subTest(gap=len(gap), text=text[-20:]):
                    start = time.perf_counter()
                    self.assertIsNone(p.tech_only.match(text))
                    read_years("3+ years of experience with " + text + ".", self.cfg)
                    read_years("3+ years of " + text + " experience.", self.cfg)
                    self.assertLess(time.perf_counter() - start, 0.05)

    def test_pathological_bodies_stay_fast(self):
        bodies = [
            ("3 years of experience with python and go, " * 40_000),
            ("MS and 3 years of experience or " * 40_000),
            ("master" + RQ + "s with 2 years " * 60_000),
        ]
        for body in bodies:
            start = time.process_time()
            read_years(body, self.cfg)
            self.assertLess(time.process_time() - start, 2.0)


class EntryWordingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = load_config()

    def test_entry_wording(self):
        self.assertNotEqual(entry_wording("This is an entry-level role for recent graduates.", self.cfg), "")
        self.assertEqual(entry_wording("We hire great engineers.", self.cfg), "")

    def test_quote_is_the_sentence(self):
        body = "We build tools. This role suits new grads who like Go. Apply now."
        self.assertEqual(entry_wording(body, self.cfg), "This role suits new grads who like Go.")

    def test_forms(self):
        for body in (
            "Early-career engineers welcome.", "0 to 2 years of experience.", "0" + EN + "2 years of experience.",
            "No experience required.", "We hire university graduates.", "Open to university grads.",
            "Recent university graduate in CS.", "Recent graduation from a CS program.", "New Grad 2026.",
        ):
            with self.subTest(body=body):
                self.assertNotEqual(entry_wording(body, self.cfg), "")

    def test_only_the_first_6000_characters(self):
        self.assertEqual(entry_wording("x " * 3000 + "Great for new grads.", self.cfg), "")
        self.assertNotEqual(entry_wording("x " * 2000 + "Great for new grads.", self.cfg), "")

    def test_graduate_degree_is_not_entry_wording(self):
        self.assertEqual(entry_wording("A university graduate degree in CS is required.", self.cfg), "")


if __name__ == "__main__":
    unittest.main()
