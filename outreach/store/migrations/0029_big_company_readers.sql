-- migrate: foreign_keys off
-- 0029: the once-a-day readers for big companies' own job lists (job plan step 3, part B). 0001 to 0028 are never
-- edited. Two new board kinds: `careers_site` (a company careers site read through the sitemap its robots.txt names:
-- Phenom, Radancy TalentBrew, SuccessFactors and plain company sites; the token is the site's host) and `jobvite` (a
-- Jobvite list page; the token is the company's Jobvite name). SQLite cannot change a CHECK in place, so `board` is
-- rebuilt: new table, copy, drop, rename, then its index again, word for word. posting, board_read, review_item,
-- evidence and board_candidate refer to board by foreign key, so the first line above runs this with foreign keys off
-- and `PRAGMA foreign_key_check` must find nothing before it commits. No view or trigger names board. The columns keep
-- their order: last_good_read_at (0009) and last_full_read_at (0016) last.
CREATE TABLE board_new (
  board_id     INTEGER PRIMARY KEY,
  company_id   INTEGER NOT NULL REFERENCES company(company_id),
  ats          TEXT NOT NULL CHECK (ats IN ('ashby','greenhouse','lever','workable','smartrecruiters',
                                            'rippling','gem','recruitee','bamboohr','dover','breezy',
                                            'workday','eightfold','oracle_orc','amazon','apple','google',
                                            'pinpoint','teamtailor','jazzhr','paycom','icims','personio',
                                            'join_com','cornerstone','successfactors','careers_site','jobvite')),
  token        TEXT NOT NULL CHECK (length(token) > 0),
  active       INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0,1)),
  -- unchanged: the board said nothing changed since the last read (a 304, or the same ids), so it clears both
  -- streaks as ok does.
  last_read    TEXT CHECK (last_read IN ('ok','empty','error','unchanged')),
  last_read_at TEXT CHECK (last_read_at IS strftime('%Y-%m-%dT%H:%M:%SZ', last_read_at)),
  empty_streak INTEGER NOT NULL DEFAULT 0 CHECK (empty_streak >= 0),
  error_streak INTEGER NOT NULL DEFAULT 0 CHECK (error_streak >= 0),
  streak_since TEXT CHECK (streak_since IS strftime('%Y-%m-%dT%H:%M:%SZ', streak_since)),
  last_error   TEXT NOT NULL DEFAULT '',
  -- What the last read saw, so the next one can ask for changes only: the ETag and a fingerprint of the job ids.
  etag              TEXT NOT NULL DEFAULT '',
  ids_fingerprint   TEXT NOT NULL DEFAULT '',
  next_read_at      TEXT CHECK (next_read_at IS strftime('%Y-%m-%dT%H:%M:%SZ', next_read_at)),  -- NULL: due now
  change_interval_s INTEGER CHECK (change_interval_s > 0),
  -- How the board was found: #31 sets it; #21 and ranking read it (a name-only stapply match is doubtful).
  found_by     TEXT NOT NULL DEFAULT 'import'
               CHECK (found_by IN ('stapply_name','slug_probe','careers_page','import','hand')),
  created_at   TEXT NOT NULL CHECK (created_at IS strftime('%Y-%m-%dT%H:%M:%SZ', created_at)),
  last_good_read_at TEXT CHECK (last_good_read_at IS strftime('%Y-%m-%dT%H:%M:%SZ', last_good_read_at)),
  last_full_read_at TEXT CHECK (last_full_read_at IS strftime('%Y-%m-%dT%H:%M:%SZ', last_full_read_at)),
  UNIQUE (ats, token),
  CHECK ((last_read IS NULL) = (last_read_at IS NULL)),
  CHECK ((last_read IS NULL) = (streak_since IS NULL)),
  CHECK (last_read IS NOT NULL OR (empty_streak = 0 AND error_streak = 0)),
  CHECK (last_read IS NOT 'ok'    OR (empty_streak = 0 AND error_streak = 0)),
  CHECK (last_read IS NOT 'unchanged' OR (empty_streak = 0 AND error_streak = 0)),
  CHECK (last_read IS NOT 'empty' OR (empty_streak >= 1 AND error_streak = 0)),
  CHECK (last_read IS NOT 'error' OR error_streak >= 1)
) STRICT;

INSERT INTO board_new(board_id, company_id, ats, token, active, last_read, last_read_at, empty_streak, error_streak,
                      streak_since, last_error, etag, ids_fingerprint, next_read_at, change_interval_s, found_by,
                      created_at, last_good_read_at, last_full_read_at)
  SELECT board_id, company_id, ats, token, active, last_read, last_read_at, empty_streak, error_streak,
         streak_since, last_error, etag, ids_fingerprint, next_read_at, change_interval_s, found_by,
         created_at, last_good_read_at, last_full_read_at FROM board;
DROP TABLE board;
ALTER TABLE board_new RENAME TO board;
CREATE INDEX board_company ON board(company_id);

-- One row per board a once-a-day reader reads (outreach/crawl/daily): when it last tried and last read well, how many
-- reads in a row failed and since when (`out_at`), and when it may try again. `stop_key` is what a refusal stops for
-- the day: a Workday data center (wd12.myworkdayjobs.com), a careers site's host, or jobs.jobvite.com.
CREATE TABLE source_read (
  board_id    INTEGER PRIMARY KEY REFERENCES board(board_id),
  reader      TEXT NOT NULL CHECK (reader IN ('workday_sitemap','careers_site','jobvite')),
  stop_key    TEXT NOT NULL CHECK (length(stop_key) > 0),
  last_try_at TEXT CHECK (last_try_at IS strftime('%Y-%m-%dT%H:%M:%SZ', last_try_at)),
  last_ok_at  TEXT CHECK (last_ok_at IS strftime('%Y-%m-%dT%H:%M:%SZ', last_ok_at)),
  out_at      TEXT CHECK (out_at IS strftime('%Y-%m-%dT%H:%M:%SZ', out_at)),
  fails       INTEGER NOT NULL DEFAULT 0 CHECK (fails >= 0),
  next_try_at TEXT CHECK (next_try_at IS strftime('%Y-%m-%dT%H:%M:%SZ', next_try_at)),
  last_error  TEXT NOT NULL DEFAULT '',
  CHECK ((fails = 0) = (out_at IS NULL))
) STRICT;

-- A host or data center a reader stopped for the day: a 429, a 403, a challenge page, a timeout or a server error. No
-- request of that reader goes to it before `ends_at`; `began_at` is when the outage began and stays until it answers
-- well.
CREATE TABLE source_stop (
  reader   TEXT NOT NULL CHECK (reader IN ('workday_sitemap','careers_site','jobvite')),
  stop_key TEXT NOT NULL CHECK (length(stop_key) > 0),
  began_at TEXT NOT NULL CHECK (began_at IS strftime('%Y-%m-%dT%H:%M:%SZ', began_at)),
  ends_at  TEXT NOT NULL CHECK (ends_at IS strftime('%Y-%m-%dT%H:%M:%SZ', ends_at)),
  why      TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (reader, stop_key)
) STRICT;

-- robots.txt per host, kept a day (RFC 9309 caching), so a host is asked for it at most once a day.
CREATE TABLE robots_txt (
  host       TEXT PRIMARY KEY CHECK (length(host) > 0),
  fetched_at TEXT NOT NULL CHECK (fetched_at IS strftime('%Y-%m-%dT%H:%M:%SZ', fetched_at)),
  status     INTEGER NOT NULL,
  body       TEXT NOT NULL DEFAULT ''
) STRICT;
