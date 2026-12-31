"""The sender's tick reads calls from the mail it reads (Dec 21): a hiring system's next steps email waits on Today,
and a message is read once. FakeGmail, a scratch store, a made-up company and example addresses."""
from tests.hiretest import use_made_up_domains
from tests.storetest import seed_company
from tests.test_sending_tick import Base


class CallsTest(Base):
    def test_a_next_steps_email_from_a_hiring_system_waits_on_today_and_is_read_once(self):
        use_made_up_domains(self)
        seed_company(self.db, "Fernvale")
        self.tick()
        self.gmail.deliver_unrelated("Fernvale <recruiting+1-ab@hire.example>", "Fernvale - Engineer - Next Steps")
        self.clock.advance(minutes=10)
        report = self.tick()
        self.assertIn("1 new call read from mail, waiting on Today", report.lines)
        rows = self.db.execute("SELECT c.status, c.signal, co.name FROM interview_call c JOIN company co "
                               "USING (company_id)").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("new", "ats_next_steps", "Fernvale")])
        self.clock.advance(minutes=10)
        self.tick()
        self.assertEqual(self.db.execute("SELECT count(*) FROM interview_call").fetchone()[0], 1)
        self.assertEqual(self.problems, [])


class CallChangesTest(Base):
    def test_a_cancel_notice_for_the_held_call_waits_on_today_and_changes_nothing_yet(self):
        use_made_up_domains(self)
        fern = seed_company(self.db, "Fernvale")
        day = "2026-11-04"  # two days after the fake clock's Monday
        self.db.execute("INSERT INTO interview_record(company_id, channel, stage, source, first_call_on, recorded_at) "
                        "VALUES (?, 'application', 'first_call', 'his file', ?, '2026-01-01T00:00:00Z')", (fern, day))
        self.tick()
        self.gmail.deliver_unrelated("Fernvale <recruiting@hire.example>", "Your interview with Fernvale has been cancelled")
        self.clock.advance(minutes=10)
        report = self.tick()
        self.assertIn("1 call cancelled or moved in the mail, waiting on Today", report.lines)
        rows = self.db.execute("SELECT kind, status, old_on, signal FROM call_change").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("cancel", "new", day, "booking")])
        self.assertEqual(self.db.execute("SELECT first_call_on FROM interview_record").fetchone()[0], day)
        self.assertEqual(self.db.execute("SELECT count(*) FROM interview_call").fetchone()[0], 0)
        self.assertEqual(self.problems, [])
