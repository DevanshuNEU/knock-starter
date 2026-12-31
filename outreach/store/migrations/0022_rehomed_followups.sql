-- 0022: follow-ups for the resting account's threads (#9 ruling 2026-11-26). 0001 to 0021 are never edited.
-- `message.new_thread` = 1 marks a follow-up that goes out as a new email in a new thread from the touch's (new)
-- account, not as a reply in the first email's thread: the first email sits in a mailbox that no longer sends.
-- `touch.rehomed_at` is when the touch moved to another account. Its first email was sent by the old account, so the
-- new account's bounce rate over its last 100 first emails never counts it. ADD COLUMN keeps every row, index and
-- trigger as it is (no table rebuild).
ALTER TABLE message ADD COLUMN new_thread INTEGER NOT NULL DEFAULT 0 CHECK (new_thread IN (0, 1));
ALTER TABLE touch ADD COLUMN rehomed_at TEXT CHECK (rehomed_at IS strftime('%Y-%m-%dT%H:%M:%SZ', rehomed_at));
