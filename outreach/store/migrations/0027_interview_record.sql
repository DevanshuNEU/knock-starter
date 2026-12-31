-- 0027: one interview record per company (job plan step 2, record outcomes). 0001 to 0026 are never edited.
-- How the first call came (channel), where it stands (stage), what came of it when known (outcome) and where that
-- fact comes from (source). Written only by `python -m outreach.interviews record` from his private outcomes file,
-- which lives outside every repo. A company merged away later keeps its row; every read follows `merged_into`.
-- `first_call_on` is the New York date of the first call when known. A new table only, so no table is rebuilt.
CREATE TABLE interview_record (
  company_id    INTEGER PRIMARY KEY REFERENCES company(company_id),
  channel       TEXT NOT NULL CHECK (channel IN ('inbound','note_or_referral','application','cold_email')),
  stage         TEXT NOT NULL CHECK (stage IN ('first_call','past_first_call','offer','rejected','closed_by_him',
                                                'ghosted')),
  outcome       TEXT NOT NULL DEFAULT '' CHECK (length(outcome) <= 200),
  source        TEXT NOT NULL CHECK (length(trim(source)) > 0 AND length(source) <= 200),
  first_call_on TEXT CHECK (first_call_on IS date(first_call_on)),
  recorded_at   TEXT NOT NULL CHECK (recorded_at IS strftime('%Y-%m-%dT%H:%M:%SZ', recorded_at)),
  revision      INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1)
) STRICT;
