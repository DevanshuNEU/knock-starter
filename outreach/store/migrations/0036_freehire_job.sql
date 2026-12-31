-- 0036: jobs freehire.me brought for boards Knock cannot read right now (his yes, Dec 26). 0001 to 0035 are never
-- edited. One new table, so no table is rebuilt.
--
-- `freehire_job` is one posting written from freehire.me's free API, under the source key the company's own board gives
-- the same job, so the board takes it over when it reads again. It says where the job came from and how sure Knock is
-- that it is still open: `seen_at` is when freehire.me last saw it on the employer's board, `checked_at` when Knock last
-- asked freehire.me. The posting counts as freehire.me's while its own board has not listed it since `added_at`
-- (`posting.last_seen_at` <= `added_at`).
CREATE TABLE freehire_job (
  posting_id INTEGER PRIMARY KEY REFERENCES posting(posting_id),
  slug       TEXT NOT NULL UNIQUE CHECK (length(slug) > 0), -- its page: https://freehire.me/jobs/<slug>
  added_at   TEXT NOT NULL CHECK (added_at IS strftime('%Y-%m-%dT%H:%M:%SZ', added_at)),
  seen_at    TEXT CHECK (seen_at IS strftime('%Y-%m-%dT%H:%M:%SZ', seen_at)),
  checked_at TEXT NOT NULL CHECK (checked_at IS strftime('%Y-%m-%dT%H:%M:%SZ', checked_at))
) STRICT;
