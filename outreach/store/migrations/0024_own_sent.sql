-- 0024: the mail he sends himself, on every account (#351, knock-link plan Phase 2). 0001 to 0023 are never edited.
-- `own_sent` keeps one row per email he sent by hand (Knock's own sends are never in it), per mailbox, and is never
-- pruned (unlike `inbound_seen`). `match` says how it was tied to a thread: by Gmail thread, by its reply headers
-- naming one of Knock's Message-IDs, by an In-Reply-To naming a reply Knock stored, by the address of a person Knock
-- knows, or none. `status`: `answered` (he wrote after the person's latest reply), `known_person` (a person Knock
-- knows), `unknown` (nobody Knock knows); `confirmed` and `dismissed` are his answers in a later phase.
-- `touch.answered_at` is when he last answered that thread's reply; a reply after it waits again.
-- `sender_account.sent_cursor` is the Sent read's own cursor (a time), apart from the inbound `history_id`.
-- New table and ADD COLUMN only, so no table is rebuilt.
CREATE TABLE own_sent (
  own_id         INTEGER PRIMARY KEY,
  account_id     INTEGER NOT NULL REFERENCES sender_account(account_id),
  msg_id         TEXT NOT NULL CHECK (length(msg_id) > 0),
  rfc_message_id TEXT,
  thread_id      TEXT,
  to_addr        TEXT NOT NULL,
  subject        TEXT NOT NULL,
  sent_at        TEXT NOT NULL CHECK (sent_at IS strftime('%Y-%m-%dT%H:%M:%SZ', sent_at)),
  touch_id       INTEGER REFERENCES touch(touch_id),
  person_id      INTEGER REFERENCES person(person_id),
  match          TEXT NOT NULL CHECK (match IN ('thread','headers','in_reply_to','address','none')),
  status         TEXT NOT NULL CHECK (status IN ('answered','known_person','unknown','confirmed','dismissed')),
  UNIQUE (account_id, msg_id)
) STRICT;
CREATE INDEX own_sent_touch ON own_sent(touch_id) WHERE touch_id IS NOT NULL;
CREATE INDEX own_sent_status ON own_sent(status);

ALTER TABLE touch ADD COLUMN answered_at TEXT CHECK (answered_at IS strftime('%Y-%m-%dT%H:%M:%SZ', answered_at));
ALTER TABLE sender_account ADD COLUMN sent_cursor TEXT NOT NULL DEFAULT '';
