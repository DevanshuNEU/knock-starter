-- 0032: calls that get cancelled or moved (Dec 22, "the acme.example call kept its date after the recruiter
-- cancelled it"). 0001 to 0031 are never edited. New tables only, so no table is rebuilt.
--
-- `call_change` is one proposed change to a call Knock holds for a company: `cancel` or `move`. The call it changes is
-- the company's date from today on that a kept call (`interview_call`), his interview record's first call date or his
-- saved interview answer holds (`old_on`, and `old_at` when a kept call states the moment). A move carries the new
-- moment in `new_at` when the mail states one. `new` waits for his click on Today: `kept` is his Keep (the date was
-- cleared or moved everywhere it was held), `dismissed` is his Not right. At most one `new` change per company: a later
-- message for that company updates it.
--
-- `call_change_signal` is one mail message that cancels or moves a call (their reply, a calendar or booking notice,
-- his own reply proposing a new time), once per message per mailbox, with the company it matched and how. Like
-- `interview_signal`, only the sender's domain is kept, never an address or a body. `change_id` is the change it fed,
-- or null when it said nothing new (a calendar update that keeps the same time).
CREATE TABLE call_change (
  change_id   INTEGER PRIMARY KEY,
  company_id  INTEGER NOT NULL REFERENCES company(company_id),
  kind        TEXT NOT NULL CHECK (kind IN ('cancel','move')),
  status      TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','kept','dismissed')),
  old_on      TEXT NOT NULL CHECK (old_on IS date(old_on)),
  old_at      TEXT CHECK (old_at IS strftime('%Y-%m-%dT%H:%M:%SZ', old_at)),
  new_at      TEXT CHECK (new_at IS strftime('%Y-%m-%dT%H:%M:%SZ', new_at)),
  minutes     INTEGER CHECK (minutes IS NULL OR minutes BETWEEN 1 AND 600),
  signal      TEXT NOT NULL CHECK (signal IN ('their_reply','calendar','booking','his_reply')),
  found_at    TEXT NOT NULL CHECK (found_at IS strftime('%Y-%m-%dT%H:%M:%SZ', found_at)),
  decided_at  TEXT CHECK (decided_at IS strftime('%Y-%m-%dT%H:%M:%SZ', decided_at)),
  revision    INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
  CHECK ((status = 'new') = (decided_at IS NULL)),
  CHECK (kind = 'move' OR (new_at IS NULL AND minutes IS NULL))
) STRICT;
CREATE UNIQUE INDEX call_change_one_new ON call_change(company_id) WHERE status = 'new';

CREATE TABLE call_change_signal (
  signal_key  TEXT PRIMARY KEY CHECK (length(signal_key) > 0),
  account_id  INTEGER NOT NULL REFERENCES sender_account(account_id),
  company_id  INTEGER NOT NULL REFERENCES company(company_id),
  change_id   INTEGER REFERENCES call_change(change_id),
  kind        TEXT NOT NULL CHECK (kind IN ('cancel','move')),
  signal      TEXT NOT NULL CHECK (signal IN ('their_reply','calendar','booking','his_reply')),
  matched_by  TEXT NOT NULL CHECK (matched_by IN ('thread','ats','application','domain','time')),
  domain      TEXT NOT NULL DEFAULT '',
  subject     TEXT NOT NULL DEFAULT '' CHECK (length(subject) <= 300),
  mail_at     TEXT NOT NULL CHECK (mail_at IS strftime('%Y-%m-%dT%H:%M:%SZ', mail_at)),
  new_at      TEXT CHECK (new_at IS strftime('%Y-%m-%dT%H:%M:%SZ', new_at)),
  found_at    TEXT NOT NULL CHECK (found_at IS strftime('%Y-%m-%dT%H:%M:%SZ', found_at))
) STRICT;
CREATE INDEX call_change_signal_change ON call_change_signal(change_id) WHERE change_id IS NOT NULL;
