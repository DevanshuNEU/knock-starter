-- 0023: his answers to the Interviewing questions (#349, knock-link ruling 2026-12-16). 0001 to 0022 are never edited.
-- One row per vault mock interview folder he answered. `yes` names the company he said he is interviewing at (his
-- yes closed it as Interviewing); `no` means none of the companies Knock matched, and the folder never asks again.
-- After a yes he may give the round and the date of the next one, or skip both: `details_at` is when he saved or
-- skipped them. `outreach_touch.interview_at` is a per-touch outcome time and holds neither. A new table only, so no
-- table is rebuilt.
CREATE TABLE interview_answer (
  folder      TEXT PRIMARY KEY CHECK (length(trim(folder)) > 0),
  answer      TEXT NOT NULL CHECK (answer IN ('yes','no')),
  company_id  INTEGER REFERENCES company(company_id),
  round       TEXT NOT NULL DEFAULT '' CHECK (length(round) <= 80),
  next_on     TEXT CHECK (next_on IS date(next_on)),
  details_at  TEXT CHECK (details_at IS strftime('%Y-%m-%dT%H:%M:%SZ', details_at)),
  answered_at TEXT NOT NULL CHECK (answered_at IS strftime('%Y-%m-%dT%H:%M:%SZ', answered_at)),
  CHECK ((answer = 'yes') = (company_id IS NOT NULL)),
  CHECK (answer = 'yes' OR details_at IS NULL),
  CHECK (details_at IS NOT NULL OR (round = '' AND next_on IS NULL))
) STRICT;
CREATE INDEX interview_answer_company ON interview_answer(company_id) WHERE company_id IS NOT NULL;
