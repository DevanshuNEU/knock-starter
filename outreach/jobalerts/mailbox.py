"""The mailbox the alert reader reads: the school account in Mail.app, the one account whose message bodies
Knock can read.

Knock's Gmail accounts are signed in with `gmail.send` and `gmail.metadata` only (`outreach.sending.gmail`): headers
and a short snippet, never a body, so an alert's job links cannot be read there without a new sign-in with a wider
scope. Mail.app holds the whole message of the Exchange account the sponsor lane sends from, and the sender already
needs Mail.app open for it. So the alerts are signed up with that address, and this reads them.

One script (`ALERT_SCRIPT`) per read: for each mailbox of the account but Sent Items, Drafts and Outbox, the messages
received in the window whose sender or subject could be a Workday alert (`sender contains "workday"`, or a subject
with "job" in it), each printed as one `alert` record with its raw source, skipping the Message-IDs the reader already
handled. It starts no record after `budget` seconds or past `most` records, and then prints a last `more` record: the
rest wait for the next read. A mailbox it cannot read prints `error` and the read fails whole.

Every value reaches the script as an argument, never in its text. The client on the real runner refuses to be built
outside the live checkout; tests pass a fake runner.
"""
from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

import live_checkout
from outreach.sending.applescript import Runner, osascript_runner, parse_records
from outreach.sending.mail import GmailError
from outreach.sending.mailapp import COMMON_HANDLERS, SKIPPED_BOXES, bare, bracket, local_parts, read_local

__all__ = ["ALERT_SCRIPT", "AlertMail", "MailAppAlerts", "READ_TIMEOUT", "BUDGET_S", "MOST"]

READ_TIMEOUT = 150  # seconds for one script
BUDGET_S = 100  # no record starts after this many seconds
MOST = 60  # records printed by one read at most

# argv: account name, the window's start and end (each the local year, month, day and seconds into the day), the
# time budget in seconds, the most records, the number of mailbox names to skip, those names, then the Message-IDs
# (no brackets) already handled. Prints `alert <mailbox> <Message-ID> <date received> <sender> <subject> <source>`
# per message, `error <mailbox> <text>` for a mailbox it cannot read, and a last `more` when it stopped early.
ALERT_SCRIPT = COMMON_HANDLERS + r'''
on run argv
	my requireMail()
	set started to current date
	set acctName to item 1 of argv
	set lo to my cutoffOf(item 2 of argv, item 3 of argv, item 4 of argv, item 5 of argv)
	set hi to my cutoffOf(item 6 of argv, item 7 of argv, item 8 of argv, item 9 of argv)
	set budget to (item 10 of argv) as integer
	set most to (item 11 of argv) as integer
	set nSkip to (item 12 of argv) as integer
	set skipNames to {}
	if nSkip > 0 then set skipNames to items 13 thru (12 + nSkip) of argv
	set done to {}
	if (count of argv) > (12 + nSkip) then set done to items (13 + nSkip) thru -1 of argv
	set printed to 0
	set stopped to false
	set out to {}
	tell application "Mail"
		set boxes to (get every mailbox of account acctName)
		repeat with mb in boxes
			set boxName to name of mb
			if skipNames does not contain boxName then
				try
					set found to (messages of mb whose date received > lo and date received <= hi and (sender contains "workday" or subject contains "job"))
					repeat with h in found
						if printed >= most or (my secondsSince(started)) > budget then
							set stopped to true
							exit repeat
						end if
						set mid to message id of h
						if done does not contain mid then
							set src to ""
							try
								set src to (source of h) as text
							end try
							set end of out to my fields({"alert", my esc(boxName), my esc(mid), my isoOf(date received of h), my esc(sender of h), my esc(subject of h), my esc(src)})
							set printed to printed + 1
						end if
					end repeat
				on error errText number errNum
					set end of out to my fields({"error", my esc(boxName), my esc(errText & " (" & errNum & ")")})
				end try
			end if
			if stopped then exit repeat
		end repeat
	end tell
	if stopped then set end of out to "more"
	return my joinWith(out, linefeed)
end run
'''


@dataclass(frozen=True)
class AlertMail:
    mail_id: str  # the Message-ID, bracketed
    mailbox: str
    received_ms: int
    sender: str
    subject: str
    source: str


@dataclass(frozen=True)
class AlertPage:
    mails: tuple[AlertMail, ...]
    more: bool  # the read stopped early: messages in the window are left for the next read


class MailAppAlerts:
    """The alert read on one Mail.app account. `runner` runs a script (tests pass a fake)."""

    def __init__(self, address: str, mailapp_account: str, runner: Runner = osascript_runner):
        if runner is osascript_runner:
            live_checkout.require_live("the Mail.app alert reader")
        self.address = address
        self.mailapp_account = mailapp_account
        self._run = runner

    def read(self, start: datetime, end: datetime, done: Collection[str] = (), *, budget_s: int = BUDGET_S,
             most: int = MOST) -> AlertPage:
        """The candidate alert mails received after `start` and at or before `end`, not in `done` (Message-IDs,
        bracketed or bare). GmailError when Mail.app is closed, a mailbox cannot be read or the answer is not one
        this reads."""
        skip = list(SKIPPED_BOXES)
        ids = sorted({bare(i) for i in done} - {""})
        args = [self.mailapp_account, *local_parts(start), *local_parts(end), str(budget_s), str(most),
                str(len(skip)), *skip, *ids]
        records = parse_records(self._run(ALERT_SCRIPT, [str(a) for a in args], READ_TIMEOUT))
        mails, more = [], False
        for rec in records:
            if rec and rec[0] == "more" and len(rec) == 1:
                more = True
            elif rec and rec[0] == "error" and len(rec) == 3:
                raise GmailError("server", None, f"Mail.app could not read the mailbox {rec[1]}: {rec[2]}")
            elif rec and rec[0] == "alert" and len(rec) == 7:
                _, box, mid, received, sender, subject, source = rec
                when = read_local(received)
                if not bare(mid) or when is None:
                    continue  # no id or no date: nothing to keep it by; it is read again next time
                mails.append(AlertMail(mail_id=bracket(mid), mailbox=box, received_ms=when, sender=sender,
                                       subject=subject, source=source))
            else:
                raise GmailError("server", None, "Mail.app gave an answer the alert reader cannot read")
        return AlertPage(tuple(mails), more)
