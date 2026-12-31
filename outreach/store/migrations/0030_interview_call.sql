-- 0030: calls Knock reads from his mail (job plan, "Knock catches new calls by itself", Dec 21). 0001 to 0029 are never
-- edited. New tables only, so no table is rebuilt.
--
-- `interview_signal` is one mail message that says a call is coming (an ATS next steps email, a calendar booking or
-- invite, his own reply that picks a slot), once per message per mailbox, with the company it matched and how. Only
-- the sender's domain is kept, never an address or a body. `call_id` is the proposed call it fed, or null when it
-- said nothing new (a call already kept or recorded for that date).
--
-- `interview_call` is one proposed call per company and date: `new` waits for his click on Today, `kept` is his Keep
-- (the call joined his interview record, migration 0027), `dismissed` is his Not a call. At most one `new` call per
-- company: a later signal for that company updates it. `call_at` is the call's moment (UTC) when the mail states it.
CREATE TABLE interview_call (
  call_id     INTEGER PRIMARY KEY,
  company_id  INTEGER NOT NULL REFERENCES company(company_id),
  status      TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','kept','dismissed')),
  call_at     TEXT CHECK (call_at IS strftime('%Y-%m-%dT%H:%M:%SZ', call_at)),
  minutes     INTEGER CHECK (minutes IS NULL OR minutes BETWEEN 1 AND 600),
  channel     TEXT NOT NULL CHECK (channel IN ('inbound','note_or_referral','application','cold_email')),
  stage       TEXT NOT NULL CHECK (stage IN ('first_call','past_first_call')),
  signal      TEXT NOT NULL CHECK (signal IN ('ats_next_steps','calendar_booked','calendar_invite','slot_picked')),
  found_at    TEXT NOT NULL CHECK (found_at IS strftime('%Y-%m-%dT%H:%M:%SZ', found_at)),
  decided_at  TEXT CHECK (decided_at IS strftime('%Y-%m-%dT%H:%M:%SZ', decided_at)),
  revision    INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
  CHECK ((status = 'new') = (decided_at IS NULL))
) STRICT;
CREATE UNIQUE INDEX interview_call_one_new ON interview_call(company_id) WHERE status = 'new';
CREATE INDEX interview_call_company ON interview_call(company_id, status);

CREATE TABLE interview_signal (
  signal_key  TEXT PRIMARY KEY CHECK (length(signal_key) > 0),
  account_id  INTEGER NOT NULL REFERENCES sender_account(account_id),
  company_id  INTEGER NOT NULL REFERENCES company(company_id),
  call_id     INTEGER REFERENCES interview_call(call_id),
  kind        TEXT NOT NULL CHECK (kind IN ('ats_next_steps','calendar_booked','calendar_invite','slot_picked')),
  matched_by  TEXT NOT NULL CHECK (matched_by IN ('thread','ats','application','domain')),
  domain      TEXT NOT NULL DEFAULT '',
  subject     TEXT NOT NULL DEFAULT '' CHECK (length(subject) <= 300),
  mail_at     TEXT NOT NULL CHECK (mail_at IS strftime('%Y-%m-%dT%H:%M:%SZ', mail_at)),
  call_at     TEXT CHECK (call_at IS strftime('%Y-%m-%dT%H:%M:%SZ', call_at)),
  found_at    TEXT NOT NULL CHECK (found_at IS strftime('%Y-%m-%dT%H:%M:%SZ', found_at))
) STRICT;
CREATE INDEX interview_signal_call ON interview_signal(call_id) WHERE call_id IS NOT NULL;
