"""`python -m outreach.leads poll`: read DMtheFounder's free sample once and store new founder posts (#341).

Runs only in the live checkout (it sends a real request); launchd runs it every 30 minutes
(`com.knock.outreach-leads`). With `enabled = false` in outreach/leads/config.toml it prints "leads is off" and
exits 0. A failed read prints the reason, records it for the Posts page and exits 1.
"""
from __future__ import annotations

import argparse
import sys

import live_checkout
from outreach.leads.dmtf import DmtfError, poll
from outreach.leads.rules import load_leads_config
from outreach.leads.store import record_poll
from outreach.net import UrllibClient
from outreach.store import connect, utcnow

OFF_LINE = "leads is off"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m outreach.leads")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("poll", help="read DMtheFounder's sample once and store new posts")
    return parser


def main(argv: list[str] | None = None, *, stdout=None, client=None, conn=None) -> int:
    _parser().parse_args(argv)
    stdout = stdout if stdout is not None else sys.stdout
    cfg = load_leads_config()
    if not cfg.enabled:
        print(OFF_LINE, file=stdout)
        return 0
    if client is None:
        if not live_checkout.is_live():
            print("leads poll runs only in the live checkout", file=stdout)
            return 2
        client = UrllibClient()
    own = conn is None
    conn = connect() if own else conn
    try:
        now = utcnow()
        try:
            report = poll(conn, client, now, cfg)
        except DmtfError as err:
            line = f"leads: DMtheFounder read failed: {err}"
            record_poll(conn, "dmtf", at=now, ok=False, line=line)
            print(line, file=stdout)
            return 1
        record_poll(conn, "dmtf", at=now, ok=True, line=report.line())
        print(report.line(), file=stdout)
        return 0
    finally:
        if own:
            conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
