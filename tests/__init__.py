"""
Every test process starts on scratch settings, so no test can reach live contacts, the real Gmail token, or the
live store, even when the suite runs inside the live checkout during a deploy. Individual test modules may point
these at their own temp folders.
"""
import os, tempfile

for _var, _prefix in (("OUTREACH_MAIL_HOME", "outreach-mail-test-"), ("OUTREACH_GMAIL_DIR", "outreach-gmail-test-"),
                       ("OUTREACH_SOURCES_DIR", "outreach-sources-test-")):
    os.environ[_var] = tempfile.mkdtemp(prefix=_prefix)
# The drafting harness reads his voice files; no test reads the real ones (#135).
os.environ["OUTREACH_VOICE_DIR"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "voice")
# Who the copy belongs to (outreach/owner.py): a made-up person, so no test reads owner/owner.toml.
os.environ["OUTREACH_OWNER"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "owner.toml")
# His signature holds his phone number and lives outside the repo (#191); no test reads the real file.
os.environ["OUTREACH_SIGNATURE"] = os.path.join(tempfile.mkdtemp(prefix="outreach-signature-test-"), "none.txt")
# His stories live in the owner folder; no test reads the real file (a missing one is what most tests want).
os.environ["OUTREACH_STORIES"] = os.path.join(tempfile.mkdtemp(prefix="outreach-stories-test-"), "none.txt")
os.environ["OUTREACH_DB"] = os.path.join(tempfile.mkdtemp(prefix="outreach-db-test-"), "outreach.db")
# The bridge reads the frozen contacted.txt; no test reads the owner folder's. A missing file is what most tests want.
os.environ["OUTREACH_CONTACTED_TXT"] = os.path.join(tempfile.mkdtemp(prefix="outreach-contacted-test-"), "none.txt")
# knock_status reads the running API's summary; no test reads the live one. Port 1 refuses at once (Knock is down),
# which is what most tests want; tests of the summary serve their own fake answer.
os.environ["OUTREACH_SUMMARY_URL"] = "http://127.0.0.1:1/api/summary"
# His mock interview folders live in the owner folder (#349); no test reads the real ones (a missing folder asks nothing).
os.environ["OUTREACH_INTERVIEW_DIR"] = os.path.join(tempfile.mkdtemp(prefix="outreach-interviews-test-"), "none")
# His interview outcomes file is private and lives outside every repo; no test reads the real one.
os.environ["OUTREACH_INTERVIEW_OUTCOMES"] = os.path.join(tempfile.mkdtemp(prefix="outreach-outcomes-test-"), "none.toml")
# No test pops a real Mac notification, even in the live checkout during a deploy test run (#153).
os.environ["OUTREACH_NO_NOTIFY"] = "1"
# No test asks a real DNS resolver (#281); a test that wants an answer injects resolvers.
os.environ["OUTREACH_NO_DNS"] = "1"
# A usable but empty H-1B list: the sending lane waits when the list cannot be read (#281), so sending tests need one.
# Tests of the list itself, or of a missing one, point OUTREACH_H1B_DIR at their own folder.
_h1b_dir = tempfile.mkdtemp(prefix="outreach-h1b-test-")
with open(os.path.join(_h1b_dir, "companies.md"), "w", encoding="utf-8") as _f:
    _f.write("# H-1B approvals by company\n\n| Company | FY2025 | Trend | USCIS name |\n| --- | --- | --- | --- |\n")
os.environ["OUTREACH_H1B_DIR"] = _h1b_dir
SCRATCH = True

# The shipped send limit is flat 200 a day (#9, 2026-11-12) and its pacing is human (#9, 2026-11-06). Most sending
# tests walk the adaptive ramp (20 up to 100, a warning steps down) with exact times, so every default `load_config()`
# in a test reads a scratch copy with the old ramp (20 to 100), the old 2 minute median gap, the old 3 first emails a
# day for a company with no size, no start or company-gap jitter and first-come order.
# `SHIPPED_SEND_CONFIG` is a made-up setup with three accounts, so the tests do not depend on the owner's own config.
import pathlib as _pathlib
from outreach.sending import config as _send_config

SHIPPED_SEND_CONFIG = _pathlib.Path(__file__).resolve().parent / "fixtures" / "sending_config.toml"
_ramp_copy = _pathlib.Path(tempfile.mkdtemp(prefix="outreach-sending-config-test-")) / "config.toml"
_ramp_text = SHIPPED_SEND_CONFIG.read_text(encoding="utf-8")
# The ramp lives in each [[account]] block now: every block gets the old ramp (20 to 100, step 10).
import re as _re
for _key, _value in (("ramp_start", 20), ("ramp_step", 10), ("ramp_floor", 20), ("ramp_ceiling", 100)):
    _ramp_text, _n = _re.subn(rf"^{_key} = .*$", f"{_key} = {_value}", _ramp_text, flags=_re.M)
    assert _n >= 1, f"tests/__init__.py: {_key} is not in config.toml"
# The shipped holidays (Thanksgiving, Christmas, New Year) would shift the business-day arithmetic of tests pinned to
# November dates, so the scratch copy has none; tests/test_sending_config.py checks the shipped list.
_ramp_text, _n = _re.subn(r"^holidays = .*$", "holidays = []", _ramp_text, flags=_re.M)
assert _n == 1, "tests/__init__.py: holidays is not in config.toml once"
for _old, _new in (("spread_gap_minutes = [2, 45]", "spread_gap_minutes = [2, 3]"),  # short gaps: tests tick a few minutes apart
                   ("per_company_daily = 2", "per_company_daily = 3"),  # the old default band (#229 ships 2)
                   ("pick_pool = 5", "pick_pool = 1"),
                   ('window_end = "17:00"', 'window_end = "15:00"'),  # the window until 2026-12-28 (#9 longer day ruling)
                   ("spread_jitter = [0.3, 1.3]", "spread_jitter = [0.4, 1.6]"),  # an average of 1: gaps to the minute
                   ("day_start_jitter_minutes = 25", "day_start_jitter_minutes = 0"),
                   ("per_company_gap_jitter_minutes = 60", "per_company_gap_jitter_minutes = 0")):
    # A line that no longer matches would leave the scratch copy on the shipped value without a word: refuse it.
    assert _ramp_text.count(_old) == 1, f"tests/__init__.py: {_old!r} is not in config.toml once"
    _ramp_text = _ramp_text.replace(_old, _new)
_ramp_copy.write_text(_ramp_text, encoding="utf-8")
_send_config.DEFAULT_PATH = _ramp_copy


def flat_200(cfg):
    """The shipped config with the old flat 200 ramp (#9, 2026-11-12, #227) set on every account."""
    from tests.sendtest import with_ramp
    return with_ramp(cfg, ramp_start=200, ramp_step=10, ramp_floor=200, ramp_ceiling=200)
_send_config.load_config.__defaults__ = (_ramp_copy,)


# This copy ships with the sender, the drafters and the founder posts switched off. The tests check how those jobs work,
# so here they are on: the full job table, and scratch copies of the three settings files with `enabled = true`.
# tests/test_owner.py checks what really ships.
import outreach.deploy as _deploy
from outreach.deploy import jobs as _jobs

_deploy.NEW_JOBS = _jobs.NEW_JOBS = _jobs.ALL_JOBS
import outreach.first_drafter.config as _first_config
import outreach.followup_drafter.config as _followup_config
import outreach.leads.rules as _leads_config


def _switched_on(module, loader, **swaps):
    text = module.CONFIG_PATH.read_text(encoding="utf-8")
    for old, new in (("\nenabled = false", "\nenabled = true"), *swaps.items()):
        text = text.replace(old, new)
    path = _pathlib.Path(tempfile.mkdtemp(prefix="outreach-switched-on-test-")) / "config.toml"
    path.write_text(text, encoding="utf-8")
    module.CONFIG_PATH = path
    getattr(loader, "__wrapped__", loader).__defaults__ = (path,)


_switched_on(_first_config, _first_config.load_drafter_config, **{'loaded_since = ""': 'loaded_since = "2026-11-16"'})
_switched_on(_followup_config, _followup_config.load_drafter_config)
_switched_on(_leads_config, _leads_config.load_leads_config)


# No test reaches the network or opens a browser. Every urllib request (urlopen and any custom opener) goes through
# OpenerDirector.open, so that is where loopback-only is enforced; tests that serve on 127.0.0.1 keep working. The
# error is a BaseException so code under test that catches Exception cannot swallow it.
import urllib.parse as _parse
import urllib.request as _request
import webbrowser as _webbrowser


class NetworkUsedInTest(BaseException):
    """A test tried to reach a host other than this machine, or to open a browser."""


_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
_real_opener_open = _request.OpenerDirector.open


def _loopback_only(self, fullurl, *args, **kwargs):
    url = fullurl.full_url if isinstance(fullurl, _request.Request) else str(fullurl)
    host = (_parse.urlsplit(url).hostname or "").lower()
    if host not in _LOOPBACK:
        raise NetworkUsedInTest(f"a test tried to reach {host or url!r}; tests use fakes or 127.0.0.1 only")
    return _real_opener_open(self, fullurl, *args, **kwargs)


def _no_browser(*args, **kwargs):
    raise NetworkUsedInTest("a test tried to open a browser")


_request.OpenerDirector.open = _loopback_only
_webbrowser.open = _webbrowser.open_new = _webbrowser.open_new_tab = _no_browser
