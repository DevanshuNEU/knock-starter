"""`python -m outreach.everify run [--dry-run]`: look up E-Verify for the companies on Apply today and the ones he
applied to, politely (`outreach.everify.run`).

A real run sends requests to the public E-Verify Employer Search and writes the store: one lookup row per company and
an `everify` fact when the answer is clear. `--dry-run` prints what is due and sends nothing. The store is
`OUTREACH_DB` or the live one (opening the live store outside the live checkout is refused).
"""
from __future__ import annotations

import argparse
import sys

from outreach.everify.run import DAY_CAP, due, looked_today, run, stopped_today
from outreach.everify.search import Search
from outreach.net import UrllibClient
from outreach.store import connect, utcnow


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m outreach.everify", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="look up what is due, at most 20 a day")
    r.add_argument("--dry-run", action="store_true", help="print what is due and send nothing")
    args = parser.parse_args(argv)

    conn = connect()
    try:
        now = utcnow()
        if args.dry_run:
            todo = due(conn, now)
            why = stopped_today(conn, now)
            print(f"{len(todo)} companies due; {looked_today(conn, now)} of {DAY_CAP} lookups made today"
                  + (f"; stopped for the day ({why})" if why else ""))
            for cid, name in todo:
                print(f"  {name} (company {cid})")
            return 0
        report = run(conn, lambda: Search(UrllibClient("declared", timeout_s=120, max_bytes=60_000_000)))
        print("\n".join(report.lines()))
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
