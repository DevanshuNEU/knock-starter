"""Whose first emails go first (#9 sending order ruling, 2026-12-28): new companies, then the Apollo list where a job
fits him, then the rest of that list, then follow-ups; and what a list email waits for so a new one keeps its place."""
import random
import sqlite3
import unittest
from datetime import timedelta
from pathlib import Path

from outreach.pipeline import fitting
from outreach.sending import projection, queue
from tests.sendtest import put_day, seed_sent
from tests.test_pipeline_joblist import NOW, JobListCase
from tests.test_sending_firsts_first import FLOOR, MON_DAY, STRICT, Base, in_play, ny

MIGRATION = Path(__file__).parents[1] / "outreach/store/migrations/0037_sending_order.sql"
DAILY = STRICT.per_company_daily


class OrderBase(Base):
    def setUp(self):
        super().setUp()
        put_day(self.db, MON_DAY, 50)

    def listed(self, company=None, tz="America/New_York"):
        """An approved first email to someone from the Apollo list; returns its message id."""
        message = self.first(company, tz)
        self.db.execute("INSERT INTO apollo_person(person_id) SELECT t.person_id FROM message m JOIN touch t "
                        "USING (touch_id) WHERE m.message_id = ?", (message,))
        return message

    def fits(self, company):
        self.db.execute("INSERT INTO fitting_company(company_id, jobs) VALUES (?, 1)", (company,))
        return company

    def approved(self, message, at):
        self.db.execute("UPDATE message SET approved_at = ? WHERE message_id = ?",
                        (at.strftime("%Y-%m-%dT%H:%M:%SZ"), message))

    def order(self):
        return [q.message_id for q in queue.load_queue(self.db, STRICT)]


class TurnTest(OrderBase):
    def test_the_queue_goes_by_turn_then_first_approved(self):
        follow = self.followup()
        rest = self.listed()
        fit = self.listed(self.fits(self.company()))
        new = self.first()
        newer = self.first()
        for n, message in enumerate((follow, rest, fit, new, newer)):
            self.approved(message, ny(1, 9, n))  # the list was approved long before the new ones
        self.assertEqual(self.order(), [new, newer, fit, rest, follow])

    def test_his_clicks_still_go_before_every_turn(self):
        new, rest, follow = self.first(), self.listed(), self.followup()
        self.db.execute("UPDATE message SET priority = 'next' WHERE message_id = ?", (rest,))
        self.assertEqual(self.order(), [rest, new, follow])
        self.assertEqual(self.pick(ny(2, 9)).message_id, rest)

    def test_the_mark_is_the_persons_not_the_companys(self):
        company = self.company()
        listed, new = self.listed(company), self.first(company)
        self.assertEqual([q.turn for q in queue.load_queue(self.db, STRICT)], [queue.NEW, queue.LIST_REST])
        self.assertEqual(self.order(), [new, listed])

    def test_the_order_follows_a_job_that_opens_and_closes(self):
        company = self.company()
        first, second = self.listed(), self.listed(company)
        self.assertEqual(self.order(), [first, second])
        self.fits(company)
        self.assertEqual(self.order(), [second, first])
        self.db.execute("DELETE FROM fitting_company")
        self.assertEqual(self.order(), [first, second])

    def test_a_job_at_a_merged_company_counts_for_the_survivor(self):
        gone, company = self.fits(self.company()), self.company()
        self.db.execute("UPDATE company SET status = 'removed', remove_reason = 'merged', merged_into = ? "
                        "WHERE company_id = ?", (company, gone))
        self.listed(company)
        self.assertEqual([q.turn for q in queue.load_queue(self.db, STRICT)], [queue.LIST_FITS])

    def test_chance_never_mixes_two_turns(self):
        rest = {self.listed() for _ in range(6)}
        fit = {self.listed(self.fits(self.company())) for _ in range(2)}
        new = {self.first() for _ in range(2)}

        def picked():
            return {self.pick(ny(2, 9), rng=random.Random(s), pool=5).message_id for s in range(40)}
        self.assertEqual(picked(), new)
        self.db.execute(f"UPDATE message SET state = 'skipped' WHERE message_id IN ({','.join(map(str, new))})")
        self.assertEqual(picked(), fit)
        self.db.execute(f"UPDATE message SET state = 'skipped' WHERE message_id IN ({','.join(map(str, fit))})")
        self.assertLess(picked(), rest)

    def test_a_new_email_goes_first_even_when_the_lists_window_closes_sooner(self):
        self.listed(tz="America/New_York")
        new = self.first(tz="America/Los_Angeles")
        self.assertEqual(self.pick(ny(2, 11, 30)).message_id, new)

    def test_a_list_email_goes_before_a_follow_up(self):
        self.followup()
        listed = self.listed()
        self.assertEqual(self.pick(ny(2, 9)).message_id, listed)

    def test_a_floor_follow_up_still_goes_before_the_list(self):
        self.listed()
        follow = self.followup()
        self.assertEqual(self.pick(ny(2, 9), FLOOR).message_id, follow)


class YieldTest(OrderBase):
    """A ready list email waits when it would cost a new one its place today."""

    def test_it_leaves_its_companys_last_first_email_today_to_a_new_person(self):
        company = self.company()
        for n in range(DAILY - 1):
            seed_sent(self.db, self.person(company), at=ny(2, 8) - timedelta(hours=n + 2))
        new = self.first(company, tz="America/Los_Angeles")  # their hours open at 11:00 New York
        listed = self.listed(company)
        self.db.execute("UPDATE message SET sent_at = '2026-11-02T06:00:00Z' WHERE state = 'sent'")
        found = self.verdicts(ny(2, 9))
        self.assertEqual(found[new].reason, "window")
        self.assertEqual((found[listed].reason, found[listed].text), ("firsts_first", queue.NEW_FIRST_TEXT))
        self.assertEqual(found[listed].earliest_at, ny(3, 8))

    def test_it_never_holds_its_company_past_the_new_ones_moment(self):
        company = self.company()
        new = self.first(company, tz="America/Los_Angeles")
        listed = self.listed(company)
        found = self.verdicts(ny(2, 10, 30))  # sent now, it would hold the company until 11:30 at least
        self.assertEqual((found[listed].reason, found[listed].earliest_at), ("firsts_first", found[new].earliest_at))
        self.assertEqual(self.verdicts(ny(2, 8, 30))[listed].reason, "ready", "the gap is over by 11:00")

    def test_it_leaves_the_accounts_last_room_to_new_ones(self):
        self.db.execute("UPDATE send_day SET send_limit = 1")
        self.first(tz="America/Los_Angeles")
        listed = self.listed()
        self.assertEqual(self.verdicts(ny(2, 9))[listed].reason, "firsts_first")
        self.db.execute("UPDATE send_day SET send_limit = 2")
        self.assertEqual(self.verdicts(ny(2, 9))[listed].reason, "ready")

    def test_nothing_waits_when_no_new_email_can_go_today(self):
        company = self.company()
        new = self.first(company)
        self.db.execute("UPDATE company SET status = 'working', paused_at = '2026-11-01T12:00:00Z' "
                        "WHERE company_id = ?", (company,))
        listed = self.listed()
        found = self.verdicts(ny(2, 9))
        self.assertEqual((found[new].reason, found[listed].reason), ("company_paused", "ready"))


class ProjectionTest(OrderBase):
    def times(self, now):
        p = queue.prepare(self.db, now, STRICT, in_play(self.db, STRICT), day=None)
        return projection.project(p, now, STRICT).times

    def test_the_send_times_match_the_order(self):
        rest = [self.listed() for _ in range(3)]
        fit = [self.listed(self.fits(self.company())) for _ in range(2)]
        new = [self.first() for _ in range(2)]
        follow = self.followup()
        times = self.times(ny(2, 9))
        self.assertEqual(sorted(times, key=times.get), new + fit + rest + [follow])

    def test_a_new_company_goes_the_same_day_in_front_of_a_long_list(self):
        for _ in range(120):
            self.listed()
        company = self.company()
        new = [self.first(company) for _ in range(DAILY)]
        times = self.times(ny(2, 9))
        self.assertTrue(all(times[m] < ny(2, 15, 1) for m in new), [times[m] for m in new])

    def test_a_list_email_that_waits_for_a_new_one_goes_later(self):
        company = self.company()
        new = self.first(company, tz="America/Los_Angeles")
        listed = self.listed(company)
        times = self.times(ny(2, 10, 30))
        self.assertLess(times[new], times[listed])


class FittingTest(JobListCase):
    """`fitting.refresh`: which companies have an open job that fits him."""

    def held(self):
        return dict(self.conn.execute("SELECT company_id, jobs FROM fitting_company").fetchall())

    def test_it_holds_the_companies_of_the_your_level_tab(self):
        two, senior, none = self.company(), self.company(), self.company()
        self.job(two), self.job(two)
        self.job(senior, "Senior Engineer", tier="senior", ok=0)
        self.assertEqual(fitting.refresh(self.conn, NOW), 1)
        self.assertEqual(self.held(), {two: 2})

    def test_amazons_jobs_count_for_aws_too_and_only_that_way(self):
        amazon, aws, other = self.company(), self.company(), self.company()
        self.conn.execute("UPDATE company SET name = 'Amazon' WHERE company_id = ?", (amazon,))
        self.conn.execute("UPDATE company SET name = 'Amazon Web Services (AWS)' WHERE company_id = ?", (aws,))
        fitting.refresh(self.conn, NOW)
        self.assertEqual(self.held(), {}, "no job at Amazon, none for AWS")
        self.job(amazon), self.job(amazon), self.job(other)
        fitting.refresh(self.conn, NOW)
        self.assertEqual(self.held(), {amazon: 2, aws: 2, other: 1})
        self.job(aws)
        fitting.refresh(self.conn, NOW)
        self.assertEqual(self.held(), {amazon: 2, aws: 3, other: 1}, "a job at AWS is not one at Amazon")

    def test_a_job_that_closes_takes_its_company_out_and_a_new_one_brings_it_in(self):
        one, other = self.company(), self.company()
        job = self.job(one)
        fitting.refresh(self.conn, NOW)
        self.conn.execute("UPDATE posting SET closed_at = ?, close_reason = 'hand' WHERE posting_id = ?", (NOW, job))
        self.job(other)
        fitting.refresh(self.conn, NOW)
        self.assertEqual(self.held(), {other: 1})

    def test_a_job_with_no_board_unseen_for_30_days_does_not_count(self):
        self.job(self.company(), posted="2026-09-20")
        fresh = self.company()
        self.job(fresh, posted="2026-10-20")
        fitting.refresh(self.conn, NOW)
        self.assertEqual(self.held(), {fresh: 1})

    def test_nothing_is_written_when_nothing_changed(self):
        self.job(self.company())
        fitting.refresh(self.conn, NOW)
        before = self.conn.total_changes
        fitting.refresh(self.conn, NOW)
        self.assertEqual(self.conn.total_changes, before)


class MigrationTest(unittest.TestCase):
    def test_it_marks_the_people_of_the_three_loads_and_nobody_else(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("CREATE TABLE company(company_id INTEGER PRIMARY KEY); CREATE TABLE person(person_id INTEGER "
                         "PRIMARY KEY, added_by TEXT, created_at TEXT);")
        rows = [("claude", "2026-11-16T23:10:27Z"), ("claude", "2026-11-16T23:12:34Z"), ("claude", "2026-12-28T00:28:51Z"),
                ("claude", "2026-12-28T00:31:30Z"), ("claude", "2026-12-28T02:25:44Z"),
                ("claude", "2026-11-16T21:38:00Z"), ("owner", "2026-11-16T23:11:00Z"),
                ("claude", "2026-12-28T00:32:00Z"), ("claude", "2026-12-28T20:00:00Z")]
        db.executemany("INSERT INTO person(added_by, created_at) VALUES (?, ?)", rows)
        db.executescript(MIGRATION.read_text(encoding="utf-8"))
        self.assertEqual([r[0] for r in db.execute("SELECT person_id FROM apollo_person")], [1, 2, 3, 4, 5])


if __name__ == "__main__":
    unittest.main()
