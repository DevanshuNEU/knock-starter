"""Workday job alerts by email (`outreach.jobalerts`).

  python -m outreach.jobalerts run              read the alert emails in Mail.app and store their jobs (live only)
  python -m outreach.jobalerts rank             the boards the Needs you item lists, with fitting jobs a month
  python -m outreach.jobalerts parse FILE...    what the parser reads in saved emails (.eml); writes nothing
  python -m outreach.jobalerts ingest FILE...   store saved emails as alerts, on a scratch OUTREACH_DB only

`run` reads Mail.app on the sender account of kind mailapp (`outreach/sending/config.toml`) and writes the store; it
sends no request to Workday or anywhere else. The launchd job runs it every hour. `rank` and `parse` only read.
`ingest` refuses the live store: it is for fixtures and a store copy.
"""
from __future__ import annotations

import argparse
import sys
from email import message_from_string, policy
from email.utils import parsedate_to_datetime
from pathlib import Path

from outreach.jobalerts.config import load_alert_config
from outreach.jobalerts.parse import parse_alert
from outreach.jobalerts.rank import ranked_boards
from outreach.store import connect, db_path, is_live_path, utcnow


def mailbox_account():
    """The sender account the alerts are read from: the first of kind mailapp."""
    from outreach.sending.config import load_config
    for account in load_config().accounts:
        if account.kind == "mailapp" and account.mailapp_account:
            return account
    raise SystemExit("no Mail.app account in outreach/sending/config.toml: the alert reader has no mailbox")


def _source(path: str) -> str:
    return Path(path).read_bytes().decode("utf-8", "replace")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m outreach.jobalerts", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run", help="read the alert emails and store their jobs (live checkout only)")
    sub.add_parser("rank", help="the boards the Needs you item lists")
    p = sub.add_parser("parse", help="print what the parser reads in saved emails")
    p.add_argument("files", nargs="+")
    i = sub.add_parser("ingest", help="store saved emails as alerts (scratch OUTREACH_DB only)")
    i.add_argument("files", nargs="+")
    args = parser.parse_args(argv)
    cfg = load_alert_config()

    if args.command == "parse":
        for name in args.files:
            got = parse_alert(_source(name))
            print(f"{name}: {got.result}, {len(got.jobs)} jobs ({got.sender} | {got.subject})")
            for job in got.jobs:
                print(f"  {job.req_id}  {job.title}  [{job.location or 'no place'}]  {job.token}{job.path}")
        return 0

    if args.command == "ingest" and is_live_path(db_path()):
        raise SystemExit("ingest stores saved emails as alerts; it runs on a scratch OUTREACH_DB only, never the live "
                         "store")

    conn = connect()
    try:
        if args.command == "rank":
            boards = ranked_boards(conn, top=cfg.top, window_days=cfg.window_days)
            total = 0.0
            for n, b in enumerate(boards, 1):
                total += b.per_month
                print(f"{n:>3}  {b.per_month:5.1f}/month  {b.company}  {b.careers_url}")
            print(f"{len(boards)} boards, about {round(total)} fitting jobs a month")
            return 0

        from outreach.crawl.tick import resolve_combiner
        combiner = resolve_combiner(conn)
        if args.command == "ingest":
            from outreach.jobalerts.ingest import ingest_mail
            for name in args.files:
                source = _source(name)
                msg = message_from_string(source, policy=policy.default)
                mail_id = str(msg.get("Message-ID", "") or f"<{Path(name).name}@file>").strip()
                try:
                    received_ms = int(parsedate_to_datetime(str(msg.get("Date"))).timestamp() * 1000)
                except (TypeError, ValueError):
                    raise SystemExit(f"{name} has no Date header to file it by") from None
                got = ingest_mail(conn, account="file", mail_id=mail_id, received_ms=received_ms,
                                  parsed=parse_alert(source), now=utcnow(), combiner=combiner)
                print(f"{name}: {got.result}, {got.jobs} jobs, {got.new} new postings, {got.known} known, "
                      f"{got.waiting} waiting for a board")
            return 0

        from outreach.jobalerts.mailbox import MailAppAlerts
        from outreach.jobalerts.run import run
        account = mailbox_account()
        box = MailAppAlerts(account.address, account.mailapp_account)
        report = run(conn, box, cfg, now_fn=utcnow, combiner=combiner)
        print("\n".join(report.lines()))
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
