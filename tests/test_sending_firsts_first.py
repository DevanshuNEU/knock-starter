"""First emails before follow-ups (#9 first emails first ruling, 2026-11-27, #324): the pick, the day plan's room and
company rules, the floor, his clicks and the projection."""
import dataclasses
import random
import unittest
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from outreach.sending import accounts as _accounts
from outreach.sending import projection, queue, ramp
from outreach.sending.accounts import in_play
from outreach.sending.config import load_config
from tests.sendtest import UTC, put_day, seed_email_person, seed_message, seed_sent, solo, with_ramp
from tests.storetest import fresh_store, seed_company

STRICT = dataclasses.replace(with_ramp(solo(load_config()), ramp_floor=1), followup_floor_per_day=0)
FLOOR = dataclasses.replace(STRICT, followup_floor_per_day=2)
NY = ZoneInfo("America/New_York")
MON_DAY = date(2026, 11, 2)


def ny(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=NY).astimezone(UTC)


class Base(unittest.TestCase):
    def setUp(self):
        self.db = fresh_store()
        self.addCleanup(self.db.close)
        self.n = 0

    def company(self):
        self.n += 1
        return seed_company(self.db, f"C{self.n}")

    def person(self, company, tz="America/New_York"):
        self.n += 1
        return seed_email_person(self.db, company, f"P{self.n}", f"p{self.n}@c{self.n}.test", tz=tz)

    def first(self, company=None, tz="America/New_York"):
        """An approved first email; returns its message id."""
        return seed_message(self.db, self.person(company or self.company(), tz))

    def followup(self, company=None, tz="America/New_York"):
        """An approved follow-up due Monday, its first email sent a week before; returns its message id."""
        person = self.person(company or self.company(), tz)
        seed_sent(self.db, person, at=ny(2, 9) - timedelta(days=7))
        return seed_message(self.db, person, seq=1, due_on="2026-11-02")

    def verdicts(self, now, cfg=STRICT):
        day = ramp.open_day(self.db, _accounts.primary(self.db, cfg), now, cfg)
        return {v.message_id: v for v in queue.verdicts(self.db, now, cfg, in_play(self.db, cfg), day=day, gate=None)}

    def pick(self, now, cfg=STRICT, rng=None, pool=1):
        found = list(self.verdicts(now, cfg).values())
        return queue.pick(found, queue.load_queue(self.db, cfg), rng, pool, now=now, cfg=cfg,
                          account=cfg.accounts[0].address)


class PickTest(Base):
    def test_a_ready_first_email_goes_before_a_ready_follow_up(self):
        put_day(self.db, MON_DAY, 50)
        follow = self.followup()  # approved first, so it is first in queue order
        first = self.first()
        self.assertEqual({self.verdicts(ny(2, 9))[m].reason for m in (follow, first)}, {"ready"})
        self.assertEqual(self.pick(ny(2, 9)).message_id, first)
        picked = {self.pick(ny(2, 9), rng=random.Random(s), pool=5).message_id for s in range(40)}
        self.assertEqual(picked, {first})

    def test_a_first_email_wins_even_when_the_follow_up_window_closes_sooner(self):
        put_day(self.db, MON_DAY, 50)
        follow = self.followup(tz="America/New_York")
        first = self.first(tz="America/Los_Angeles")
        now = ny(2, 14, 50)
        self.assertEqual(self.verdicts(now)[follow].reason, "ready")
        self.assertEqual(self.pick(now).message_id, first)

    def test_with_no_first_email_ready_a_follow_up_goes(self):
        put_day(self.db, MON_DAY, 50)
        follow = self.followup()
        self.assertEqual(self.pick(ny(2, 9)).message_id, follow)


class RoomTest(Base):
    def test_a_follow_up_waits_when_todays_first_emails_take_the_room(self):
        put_day(self.db, MON_DAY, 3)
        firsts = [self.first() for _ in range(3)]
        follow = self.followup()
        found = self.verdicts(ny(2, 9))
        self.assertEqual({found[m].reason for m in firsts}, {"ready"})
        v = found[follow]
        self.assertEqual((v.reason, v.earliest_at, v.text), ("firsts_first", ny(3, 8), queue.FIRSTS_ROOM_TEXT))
        self.assertFalse(v.ahead)

    def test_a_follow_up_takes_the_room_first_emails_leave(self):
        put_day(self.db, MON_DAY, 4)
        for _ in range(3):
            self.first()
        follow = self.followup()
        self.assertEqual(self.verdicts(ny(2, 9))[follow].reason, "ready")

    def test_a_first_email_that_waits_for_tomorrow_takes_no_room(self):
        put_day(self.db, MON_DAY, 5)
        busy = self.company()
        for _ in range(3):  # the test config's company limit is 3 first emails a day
            seed_sent(self.db, self.person(busy), at=ny(2, 8, 5))
        capped = self.first(busy)
        self.first()
        follow = self.followup()
        found = self.verdicts(ny(2, 9))
        self.assertEqual(found[capped].reason, "per_company_limit")
        # 5 a day, 3 sent: 2 left, and only one first email can still go today.
        self.assertEqual(found[follow].reason, "ready")

    def test_strict_with_no_floor_and_room_for_follow_ups_once_the_first_emails_are_out(self):
        put_day(self.db, MON_DAY, 3)
        for _ in range(2):
            seed_sent(self.db, self.person(self.company()), at=ny(2, 8, 5))
        self.first()
        follow = self.followup()
        self.assertEqual(self.verdicts(ny(2, 9))[follow].reason, "firsts_first")


class CompanyTest(Base):
    def test_a_follow_up_waits_when_it_would_push_back_a_first_email_to_its_company(self):
        put_day(self.db, MON_DAY, 50)
        shared = self.company()
        first = self.first(shared, tz="America/Chicago")  # 08:00 Chicago is 09:00 New York
        follow = self.followup(shared)
        found = self.verdicts(ny(2, 8, 30))
        self.assertEqual(found[first].reason, "window")
        v = found[follow]
        self.assertEqual((v.reason, v.earliest_at, v.text), ("firsts_first", ny(2, 9), queue.FIRSTS_COMPANY_TEXT))

    def test_a_first_email_far_enough_away_does_not_hold_the_follow_up(self):
        put_day(self.db, MON_DAY, 50)
        shared = self.company()
        self.first(shared, tz="America/Los_Angeles")  # 08:00 Los Angeles is 11:00 New York, past a 60 minute gap
        follow = self.followup(shared)
        self.assertEqual(self.verdicts(ny(2, 8, 30))[follow].reason, "ready")

    def test_a_first_email_to_another_company_does_not_hold_it(self):
        put_day(self.db, MON_DAY, 50)
        self.first(tz="America/Chicago")
        follow = self.followup()
        self.assertEqual(self.verdicts(ny(2, 8, 30))[follow].reason, "ready")


class FloorTest(Base):
    def test_the_oldest_follow_ups_up_to_the_floor_rank_with_first_emails(self):
        put_day(self.db, MON_DAY, 3)
        for _ in range(3):
            self.first()
        old, older, last = self.followup(), self.followup(), self.followup()
        found = self.verdicts(ny(2, 9), FLOOR)
        self.assertEqual([(found[m].reason, found[m].ahead) for m in (old, older)], [("ready", True)] * 2)
        self.assertEqual((found[last].reason, found[last].ahead), ("firsts_first", False))

    def test_follow_ups_sent_today_use_up_the_floor(self):
        put_day(self.db, MON_DAY, 4)
        for _ in range(3):
            self.first()
        person = self.person(self.company())
        seed_sent(self.db, person, at=ny(2, 9) - timedelta(days=7))
        seed_sent(self.db, person, at=ny(2, 8, 10), seq=1)  # one follow-up out already today
        one, two = self.followup(), self.followup()
        found = self.verdicts(ny(2, 9), FLOOR)
        self.assertEqual([found[one].ahead, found[two].ahead], [True, False])
        self.assertEqual(found[two].reason, "firsts_first")

    def test_a_floor_follow_up_can_be_picked_before_a_first_email(self):
        put_day(self.db, MON_DAY, 3)
        first = self.first()
        follow = self.followup()  # due at 08:00, so ahead of a first email approved at 08:30 in queue order
        self.db.execute("UPDATE message SET approved_at = '2026-11-02T13:30:00Z' WHERE message_id = ?", (first,))
        self.assertEqual(self.pick(ny(2, 9), FLOOR).message_id, follow)
        self.assertEqual(self.pick(ny(2, 9), STRICT).message_id, first)

    def test_the_shipped_floor_is_zero_first_emails_are_strictly_first(self):
        """#9 first emails first ruling (5), 2026-11-28: follow-ups are secondary; no daily floor for them."""
        self.assertEqual(load_config().followup_floor_per_day, 0)


class ClickTest(Base):
    def test_send_next_and_send_now_follow_ups_never_wait_for_first_emails(self):
        put_day(self.db, MON_DAY, 3)
        for _ in range(3):
            self.first()
        follow = self.followup()
        self.assertEqual(self.verdicts(ny(2, 9))[follow].reason, "firsts_first")
        self.db.execute("UPDATE message SET priority = 'next' WHERE message_id = ?", (follow,))
        v = self.verdicts(ny(2, 9))[follow]
        self.assertEqual((v.reason, v.ahead), ("ready", True))
        self.assertEqual(self.pick(ny(2, 9)).message_id, follow)


class ProjectionTest(Base):
    def test_the_projection_sends_first_emails_today_and_the_follow_up_on_the_next_day(self):
        put_day(self.db, MON_DAY, 3)
        firsts = [self.first() for _ in range(3)]
        follow = self.followup()
        now = ny(2, 9)
        p = queue.prepare(self.db, now, STRICT, in_play(self.db, STRICT), day=None)
        placed = projection.project(p, now, STRICT).times
        self.assertEqual({placed[m].astimezone(NY).date() for m in firsts}, {MON_DAY})
        self.assertEqual(placed[follow].astimezone(NY).date(), date(2026, 11, 3))


if __name__ == "__main__":
    unittest.main()
