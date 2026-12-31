-- 0020: the subject kind of a first email (#318, #9 subject ruling 2026-11-25). 0001 to 0019 are never edited.
-- `subject_kind` is the strategy the drafter chose for the subject: `direct` (what he wants), `story` (a true thing
-- from his work) or `mixed` (both). '' is every row from before this migration, every follow-up and every email
-- not saved by save_draft, so replies can be compared by kind only over the emails that carry one. ADD COLUMN keeps
-- every row, index and trigger as it is (no table rebuild).
ALTER TABLE message ADD COLUMN subject_kind TEXT NOT NULL DEFAULT ''
  CHECK (subject_kind IN ('', 'direct', 'story', 'mixed'));
