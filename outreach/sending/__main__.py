"""`python -m outreach.sending <command>`: the new sender from launchd and by hand (#14, Task 14).

- `run [--dry-run]`: one tick, and from `faster_from` another at each next send moment, for up to half an hour
  (`follow_on`). launchd starts it 2 minutes after the last one ended. With `--dry-run` it is one tick: it reads the
  store, Gmail and Mail.app, shows what it would do, and writes nothing. Live checkout only. The school account is read and sent
  through Mail.app (`MailAppClient`), which must be running with its Exchange account signed in.
- `status`: the sender's state, today's count, the ramp and why the next email waits, from the store at `OUTREACH_DB`
  (the live store only from the live checkout). No Gmail call.
- `whoami [--account ADDRESS]`: the address an account's Gmail token signs in as (account 1 without the flag). Live
  checkout only.
- `auth [--account ADDRESS]`: sign one Gmail account in, in the browser (writes its token: account 1 into the
  secrets folder, every other account into `<secrets folder>/<address>/`). Without the flag it is account 1, as
  before accounts. Live checkout only.
- `reopen [--dry-run] [--per-day N]`: reopen the touches closed `no_reply` on an account that no longer sends, each
  with one follow-up that goes out as a new email in a new thread from the account its company is routed to (#9
  ruling 2026-11-26; `outreach/sending/rehome.py`). `--dry-run` writes nothing and prints what it would do. Live
  checkout only.
- `catchup --since YYYY-MM-DD [--apply]`: his own sent mail from that day on every account (#351): which replies
  he already answered by hand, mail to people Knock knows, mail to people it does not. It reads each account's Sent
  folder (Gmail metadata, Mail.app Sent Items in 3-day slices). Without `--apply` it is a preview: the store is opened
  read only and nothing is written. With `--apply` (#354) it records each email with the live read's rules, one short
  transaction per email, so the sender is never held; mail already recorded is skipped, so running it twice changes
  nothing. Live checkout only.
- `simulate [--days N] [--seed N]`: the two-week simulation on a temporary store and a fake Gmail; prints one line a
  day. Runs anywhere, reads neither `OUTREACH_DB` nor the real Gmail folder, and builds no Gmail client.

There is no `resume` and no `approve`: resuming after a hard block is his click in the app, and approving is the
app's route only. `run`, `whoami`, `auth`, `reopen` and `catchup` call `live_checkout.require_live` before they open
a file, a store or a client; no flag, variable or file skips it. Exit code: 0 when the tick was `ok` (or another tick
held the lock), 1 when it was partial or failed, when the catch-up could not read every account, or the command
failed (the message on stderr).
"""
import argparse
import dataclasses
import os
import random
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from datetime import datetime, timezone

import live_checkout
from outreach.drafts.checks import load_banned
from outreach.sending import follow_on
from outreach.sending.config import load_config
from outreach.sending.gmail import TOKEN_FILE, GmailClient, gmail_dir, sign_in_command, token_dir_for
from outreach.sending.mail import GmailError
from outreach.sending.mailapp import MailAppClient
from outreach.sending.notify import mac_notifier
from outreach.sending.tick import BUSY_LINE, TickDeps, run_tick
from outreach.store import StoreError, connect, db_path, describe_error
from outreach.store.timefmt import ISO_FMT

__all__ = ["main", "launchctl_loaded"]

_EXPECTED = (ValueError, OSError, StoreError, sqlite3.Error, GmailError)
LAUNCHCTL_TIMEOUT_S = 10


def launchctl_loaded(label: str) -> Callable[[], bool]:
    """A check that the launchd job `label` is loaded for this user: `launchctl print gui/<uid>/<label>` exits 0.
    The check raises when `launchctl` cannot be run; the tick then takes the job as loaded (the safe answer)."""
    def loaded() -> bool:
        target = f"gui/{os.getuid()}/{label}"
        done = subprocess.run(["launchctl", "print", target], capture_output=True, timeout=LAUNCHCTL_TIMEOUT_S,
                              check=False)
        return done.returncode == 0
    return loaded


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m outreach.sending", description="The new sender (#14).")
    sub = p.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="read the mail, settle, send at most one email an account; then again at each next send moment")
    run.add_argument("--dry-run", action="store_true", help="show what would happen and write nothing")
    sub.add_parser("status", help="the sender's state and why the next email waits (no Gmail call)")
    who = sub.add_parser("whoami", help="the address a Gmail token signs in as")
    who.add_argument("--account", metavar="ADDRESS", help="the account (default: account 1)")
    auth = sub.add_parser("auth", help="sign one Gmail account in, in the browser")
    auth.add_argument("--account", metavar="ADDRESS", help="the account to sign in (default: account 1)")
    reopen = sub.add_parser("reopen", help="reopen the resting account's quiet touches with a new-thread follow-up")
    reopen.add_argument("--dry-run", action="store_true", help="show what would happen and write nothing")
    reopen.add_argument("--per-day", type=int, default=None, metavar="N",
                        help="follow-ups due per account per business day (default 15)")
    catchup = sub.add_parser("catchup", help="his own sent mail from a day: what he answered by hand")
    catchup.add_argument("--since", required=True, metavar="YYYY-MM-DD", help="the first day to read")
    catchup.add_argument("--apply", action="store_true",
                         help="record it in the store (without it: a preview that writes nothing)")
    sim = sub.add_parser("simulate", help="ten business days on a fake Gmail and a fake clock")
    sim.add_argument("--days", type=int, default=10, metavar="N")
    sim.add_argument("--seed", type=int, default=7, metavar="N")
    return p


def _say(text: str) -> None:
    print(text, file=sys.stderr)


def _exit_code(conn: sqlite3.Connection, report, dry_run: bool) -> int:
    if report.lines == (BUSY_LINE,):
        return 0
    if report.auth not in ("ok", "skipped"):
        return 1
    if dry_run:
        return 0
    row = conn.execute("SELECT status FROM job_run WHERE job = 'sender' ORDER BY run_id DESC LIMIT 1").fetchone()
    return 0 if row is not None and row["status"] == "ok" else 1


def _clients(cfg) -> dict:
    """One GmailClient per Gmail account that has a token file, and one MailAppClient per Mail.app account (it needs
    no token: Mail.app holds the sign-in, and the client asks Mail.app through AppleScript, live checkout only). A
    Gmail account without a token gets no client: the tick counts it signed out (one notice a day naming it), and
    every other account goes on. A Mail.app account whose Mail.app is not running waits the same way."""
    out = {}
    base = gmail_dir()
    for acct in cfg.accounts:
        if acct.kind == "mailapp":
            out[acct.address] = MailAppClient(acct, reconcile_after_minutes=cfg.reconcile_after_minutes)
            continue
        folder = token_dir_for(cfg, acct.address, base)
        if os.path.exists(os.path.join(folder, TOKEN_FILE)):
            out[acct.address] = GmailClient(base, token_dir=folder, sign_in=sign_in_command(cfg, acct.address))
    return out


def _account(cfg, address: str | None):
    """The Gmail account `--account` names (account 1 without it). ValueError names what is wrong."""
    if address is None:
        return cfg.accounts[0]
    token_dir_for(cfg, address)  # ValueError for an address not in the config or a Mail.app account
    return next(a for a in cfg.accounts if a.address.lower() == address.lower())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# From the end of one run past the end of the next: launchd starts it 120 seconds later, and it can read mail for two
# minutes before it holds the Mac awake itself.
BRIDGE_S = 300


def _stay_awake(seconds: int | None = None) -> None:
    """Hold off idle sleep while this process lives, or for `seconds` (a laptop on battery sleeps after a minute). The
    lid still sleeps it, and a Mac without caffeinate sends anyway."""
    until = ["-w", str(os.getpid())] if seconds is None else ["-t", str(seconds)]
    try:
        subprocess.Popen(["/usr/bin/caffeinate", "-i", *until])
    except OSError as err:
        _say(f"caffeinate did not start ({err}); sending anyway")


def _run(dry_run: bool, *, clock: Callable[[], datetime] = _utcnow, sleep: Callable[[float], None] = time.sleep) -> int:
    """One tick, then from `faster_from` another at each next send moment, while there is one soon (`follow_on`). A tick
    that was not ok ends the run, and launchd starts the next, as before."""
    began, moment, awake = clock(), None, False
    while True:
        code, following = _tick(dry_run, clock, sleep, began, moment)
        if following is None:
            return code
        if not awake:
            _stay_awake()
            awake = True
        sleep(following.wait_s)
        moment = following.moment


def _tick(dry_run: bool, clock: Callable[[], datetime], sleep: Callable[[float], None], began: datetime,
          moment: datetime | None) -> tuple[int, follow_on.NextRun | None]:
    """One tick on its own connection, holding for `moment` after its reads: its exit code, and when to tick again
    (None: the run ends)."""
    def hold() -> None:
        left = (moment - clock()).total_seconds() if moment is not None else 0
        if left > 0:
            sleep(min(left, follow_on.LEAD_S))

    cfg = load_config()
    clients = _clients(cfg)
    conn = connect(fullfsync=True)
    try:
        banned, _ = load_banned()  # an unusable list comes back empty and blocks every claim, with a notice
        deps = TickDeps(clients=clients, clock=clock, rng=random.Random(), notify=mac_notifier,
                        old_sender_loaded=launchctl_loaded(cfg.old_sender_label), banned=banned, hold=hold)
        report = run_tick(conn, deps, cfg, dry_run=dry_run)
        print(f"{clock().strftime(ISO_FMT)} {'dry run' if dry_run else 'tick'}: auth {report.auth}, "
              f"sent {len(report.sent)}")
        for line in report.lines:
            print(f"  {line}")
        sys.stdout.flush()  # a run can go on for half an hour: its log lines should not wait for the end
        code = _exit_code(conn, report, dry_run)
        if dry_run:
            return code, None
        try:
            following = None
            if code == 0 and report.auth == "ok":
                following = follow_on.next_run(conn, cfg, now=clock(), began=began, sent=bool(report.sent))
            if following is None and follow_on.due_soon(conn, clock(), cfg):
                _stay_awake(BRIDGE_S)
            return code, following
        except sqlite3.Error as err:  # the tick itself is done and recorded: launchd starts the next one
            _say(f"the next send time could not be read ({describe_error(err)}); this run ends")
            return code, None
    finally:
        conn.close()


def _reopen(dry_run: bool, per_day: int | None, now: datetime | None) -> int:
    from outreach.sending import accounts
    from outreach.sending import calendar as cal
    from outreach.sending.rehome import DEFAULT_PER_DAY, reopen_resting
    cfg = load_config()
    moment = now or datetime.now(timezone.utc)
    conn = connect(fullfsync=True)
    try:
        report = reopen_resting(conn, cfg, today=cal.ny_date(moment, cfg), now=moment.strftime(ISO_FMT),
                                per_day=per_day or DEFAULT_PER_DAY, apply=not dry_run)
        address = {r.account_id: a for a, r in accounts.in_play(conn, cfg).items()}
        print(f"{'dry run: would reopen' if dry_run else 'reopened'} {len(report.reopened)} touches")
        for account_id, n in sorted(report.by_account().items()):
            lanes = {r.lane for r in report.reopened if r.to_account_id == account_id}
            print(f"  {n} from {address.get(account_id, account_id)} ({', '.join(sorted(lanes))} lane)")
        if report.reopened:
            print(f"  due {report.reopened[0].due_on} to {report.reopened[-1].due_on}")
        for reason, n in sorted(report.skipped_by_reason().items()):
            print(f"  left alone: {n} ({reason})")
        return 0
    finally:
        conn.close()


def _catchup(since: str, now: datetime | None, apply: bool = False) -> int:
    from outreach.sending.catchup import catch_up, open_read_only, report_lines
    try:
        day = datetime.strptime(since, "%Y-%m-%d")
    except ValueError:
        raise ValueError(f"--since must be a day like 2026-11-01, not {since!r}") from None
    moment = now or datetime.now(timezone.utc)
    if day.date() > moment.date():
        raise ValueError(f"--since {since} is in the future")
    cfg = load_config()
    # Both refuse the live store outside the live checkout. The preview cannot write; the apply writes per email.
    conn = connect(fullfsync=True) if apply else open_read_only(db_path())
    try:
        report = catch_up(conn, _clients(cfg), since, moment.strftime(ISO_FMT), apply=apply, cfg=cfg)
    finally:
        conn.close()
    for line in report_lines(report):
        print(line)
    return 1 if report.errors else 0


def _status(now: datetime | None, old_sender_loaded: Callable[[], bool] | None) -> int:
    from outreach.sending.status import queue_schedule, sending_snapshot
    cfg = load_config()
    now = now or datetime.now(timezone.utc)
    check = old_sender_loaded or launchctl_loaded(cfg.old_sender_label)
    try:
        old = bool(check())
        old_note = ""
    except Exception as err:
        old, old_note = False, f"could not tell whether the old sender is loaded ({describe_error(err)})"
    conn = connect(db_path())  # refuses the live store outside the live checkout
    try:
        snap = sending_snapshot(conn, now, cfg, old_sender_loaded=old)
        schedule = queue_schedule(conn, now, cfg, old_sender_loaded=old)
    finally:
        conn.close()
    print(f"state: {snap.state}" + (f" ({snap.paused_reason})" if snap.paused_reason else ""))
    if snap.paused_at:
        print(f"paused at: {snap.paused_at}")
    if snap.gmail_message:
        print(f"gmail: {snap.gmail_message}")
    print(f"sent today: {snap.sent_today} of {snap.limit_today}")
    for account in snap.accounts:
        print(f"  {account.address}: {account.text}")
    print(f"ramp: starts at {snap.start_limit} (level {snap.ramp_level} of {len(snap.ramp_levels)}), "
          f"{snap.next_limit_if_clean} next sending day if today is clean")
    if snap.last_step_down:
        print(f"last step down: {snap.last_step_down[0]} ({snap.last_step_down[1]})")
    print(f"signals: bounce rate {snap.bounce_rate_3d:.1%} over 3 days, {snap.gmail_errors_today} Gmail error(s) "
          f"today, {snap.stop_replies_today} stop reply(ies) today")
    if snap.imported_unverified:
        print(f"imported emails not found in Sent: {snap.imported_unverified}")
    if snap.next_send:
        message_id, when, zone = snap.next_send
        print(f"next send: message {message_id} at {when} (recipient in {zone})")
    else:
        print(f"next send: none ({snap.none_reason})")
    waiting: dict[str, int] = {}
    for verdict in schedule.values():
        waiting[verdict.reason] = waiting.get(verdict.reason, 0) + 1
    print("queue: " + (", ".join(f"{n} {reason}" for reason, n in sorted(waiting.items())) or "empty"))
    if old_note:
        print(old_note)
    return 0


def _whoami(address: str | None) -> int:
    cfg = load_config()
    acct = _account(cfg, address)
    base = gmail_dir()
    command = sign_in_command(cfg, acct.address)
    try:
        print(GmailClient(base, token_dir=token_dir_for(cfg, acct.address, base), sign_in=command).profile().email)
    except GmailError as err:
        _say(f"Gmail sign-in is not working for {acct.address} ({err}); run: {command}")
        return 1
    return 0


def _auth(address: str | None) -> int:
    from outreach.sending import gmail
    cfg = load_config()
    acct = _account(cfg, address)
    base = gmail_dir()
    return gmail.sign_in(token_dir_for(cfg, acct.address, base), base, expect=acct.address)


def _simulate(days: int, seed: int) -> int:
    from outreach.sending.simulate import TWO_WEEKS, format_table, simulate
    if days < 1:
        raise ValueError("--days must be at least 1")
    result = simulate(dataclasses.replace(TWO_WEEKS, days=days), seed=seed)
    try:
        for line in format_table(result):
            print(line)
    finally:
        result.close()
    return 0


def main(argv: Sequence[str] | None = None, *, root: str | None = None, live_root: str | None = None,
         now: datetime | None = None, old_sender_loaded: Callable[[], bool] | None = None) -> int:
    """Run one command and return the exit code. `root` and `live_root` default to this checkout and the live one;
    `now` and `old_sender_loaded` stand in for the clock and `launchctl` in tests. Outside the live checkout `run`,
    `whoami`, `auth`, `reopen` and `catchup` raise SystemExit before they open a file, the store or a client."""
    args = _parser().parse_args(argv)
    what = {"run": "the sender", "whoami": "the Gmail sign-in check", "auth": "Gmail sign-in",
            "reopen": "the reopen of resting threads", "catchup": "the catch-up of his own sent mail"}.get(args.command)
    if what is not None:
        live_checkout.require_live(what, root or live_checkout.REPO_ROOT, live_root or live_checkout.LIVE_ROOT)
    try:
        if args.command == "run":
            return _run(args.dry_run)
        if args.command == "reopen":
            return _reopen(args.dry_run, args.per_day, now)
        if args.command == "catchup":
            return _catchup(args.since, now, args.apply)
        if args.command == "status":
            return _status(now, old_sender_loaded)
        if args.command == "whoami":
            return _whoami(args.account)
        if args.command == "auth":
            return _auth(args.account)
        return _simulate(args.days, args.seed)
    except _EXPECTED as err:
        _say(f"error: {describe_error(err)}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
