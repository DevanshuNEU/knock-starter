-- 0028: the big employer list, and ten boards that are not these companies' boards any more (2026-12-21, his ranking
-- rule: big companies first, they hire through a steady process). 0001 to 0027 are never edited.
--
-- big_employer holds the companies on his big employer list (`python -m outreach.sources import-big`): the headcount
-- band (the low end: 300, 1000 or 10000 people, an estimate from public figures), the careers system as the list
-- names it, the careers page a person opens, and the company's own careers site when Knock has no reader for the
-- careers system it names (a Phenom or Radancy site in front of a Workday tenant). The careers page is NULL while the
-- list has none for the company (its careers system is not identified yet). A company with no polite way to
-- read still gets its row, so the Jobs page can list it to check by hand. IF NOT EXISTS so a second run is harmless.
CREATE TABLE IF NOT EXISTS big_employer (
  company_id     INTEGER PRIMARY KEY REFERENCES company(company_id),
  headcount_low  INTEGER NOT NULL CHECK (headcount_low IN (300, 1000, 10000)),
  careers_system TEXT NOT NULL DEFAULT '',
  careers_url    TEXT CHECK (careers_url IS NULL OR careers_url LIKE 'https://_%' OR careers_url LIKE 'http://_%'),
  site_url       TEXT CHECK (site_url IS NULL OR site_url LIKE 'https://_%' OR site_url LIKE 'http://_%'),
  added_at       TEXT NOT NULL CHECK (added_at IS strftime('%Y-%m-%dT%H:%M:%SZ', added_at)),
  updated_at     TEXT NOT NULL CHECK (updated_at IS strftime('%Y-%m-%dT%H:%M:%SZ', updated_at))
) STRICT;

-- Ten boards stop being read, each with one board event that says why; no row is deleted and read state and postings
-- stay. Meta and Intuit were matched only to other companies' boards by name (stapply). Six companies moved:
-- their old token answers 404 or reads empty, and the import adds the board they use now (Shein on Oracle, Abnormal
-- Security on Ashby, xAI on Workday, Netflix on Eightfold; Confluent is part of IBM; Whatnot is on SmartRecruiters).
-- Only active boards with these exact tokens change: a store without them, or a second run, changes nothing.
CREATE TEMP TABLE big_employer_detach AS
  SELECT b.board_id, b.company_id, b.ats, b.token, w.why FROM board b JOIN (
    SELECT 'breezy' AS ats, 'pt-git-gow-ayo' AS token, 'wrong board match: a Breezy board of another company (stapply name match), Meta has no Breezy board' AS why
    UNION ALL SELECT 'smartrecruiters', 'meta1', 'wrong board match: another company''s SmartRecruiters board (stapply name match)'
    UNION ALL SELECT 'jazzhr', 'intuit', 'wrong board match: a JazzHR board of another company (stapply name match), Intuit hires on its own careers site'
    UNION ALL SELECT 'smartrecruiters', 'intuit2', 'wrong board match: another company''s SmartRecruiters board (stapply name match)'
    UNION ALL SELECT 'greenhouse', 'xai', 'dead token: the Greenhouse board answers 404, xAI moved to Workday'
    UNION ALL SELECT 'greenhouse', 'abnormalsecurity', 'dead token: the Greenhouse board answers 404, Abnormal Security moved to Ashby'
    UNION ALL SELECT 'greenhouse', 'shein', 'dead token: the Greenhouse board answers 404, Shein moved to Oracle Recruiting'
    UNION ALL SELECT 'ashby', 'whatnot', 'dead token: the Ashby board answers 404, Whatnot hires on SmartRecruiters'
    UNION ALL SELECT 'ashby', 'confluent', 'dead token: the Ashby board reads empty, Confluent is part of IBM and hires on IBM careers'
    UNION ALL SELECT 'workday', 'netflix.wd108/Netflix', 'dead token: the Workday board reads empty, Netflix hires on Eightfold'
  ) w ON w.ats = b.ats AND w.token = b.token
  WHERE b.active = 1;

UPDATE board SET active = 0 WHERE board_id IN (SELECT board_id FROM big_employer_detach);

INSERT INTO event(at, recorded_at, entity, entity_id, company_id, kind, actor, detail, idempotency_key)
  SELECT strftime('%Y-%m-%dT%H:%M:%SZ', 'now'), strftime('%Y-%m-%dT%H:%M:%SZ', 'now'), 'board', board_id,
         company_id, 'board_detached', 'system',
         json_object('why', why, 'decided', 'owner 2026-12-21, big companies seen'),
         'big_employer_detach:' || board_id
  FROM big_employer_detach;

DROP TABLE big_employer_detach;
