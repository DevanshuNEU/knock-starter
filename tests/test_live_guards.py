"""
Guards that keep a worktree away from the live system: real Gmail use happens only from the live checkout, with no
switch to turn that off. Nothing here sends mail or reads a real token. These tests pass in a worktree and in the live
checkout alike.

Run from the project root:  python3 -m unittest discover -s tests -t .
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import live_checkout  # noqa: E402


class LiveCheckout(unittest.TestCase):
    def test_a_root_is_live_only_when_it_is_the_live_root(self):
        live = tempfile.mkdtemp(prefix="outreach-live-test-")
        self.assertTrue(live_checkout.is_live(live, live_root=live))
        self.assertFalse(live_checkout.is_live(ROOT, live_root=live))

    def test_no_environment_variable_moves_the_live_root(self):
        out = subprocess.run([sys.executable, "-c", "import live_checkout; print(live_checkout.LIVE_ROOT)"],
                             cwd=ROOT, capture_output=True, text=True,
                             env={**os.environ, "OUTREACH_LIVE_ROOT": "/tmp/elsewhere"})
        self.assertEqual(out.stdout.strip(), os.path.expanduser("~/Knock"))

    def test_require_live_exits_without_offering_a_bypass(self):
        live = tempfile.mkdtemp(prefix="outreach-live-test-")
        with self.assertRaises(SystemExit) as cm:
            live_checkout.require_live("sending", ROOT, live_root=live)
        self.assertIn("live checkout", str(cm.exception.code))
        self.assertNotIn("allow", str(cm.exception.code).lower())

    def test_no_bypass_flag_exists(self):
        for path in ("live_checkout.py", "outreach/sending/gmail.py", "outreach/sending/__main__.py"):
            self.assertNotIn("allow-non-live", open(os.path.join(ROOT, path)).read(), path)


class TestsRunOnScratchSettings(unittest.TestCase):
    """Every test process gets scratch settings from tests/__init__.py, even in the live checkout."""
    def test_scratch_settings_are_set_for_every_test(self):
        import tests
        for var in ("OUTREACH_MAIL_HOME", "OUTREACH_GMAIL_DIR", "OUTREACH_DB"):
            value = os.environ.get(var, "")          # never assert on os.environ itself: a failure would print it
            self.assertTrue(value, f"{var} is not set")
            self.assertTrue(os.path.realpath(value).startswith(os.path.realpath(tempfile.gettempdir())), f"{var} is not a temp path")
        self.assertTrue(tests.SCRATCH)


if __name__ == "__main__":
    unittest.main()
