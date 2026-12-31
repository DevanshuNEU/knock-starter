-- 0031: E-Verify by lookup for the jobs he is about to apply to (job plan step 7, his ruling of Dec 21). 0001 to 0030
-- are never edited. New tables only, so no table is rebuilt.
--
-- `everify_lookup` is the one lookup Knock made for a company in the public E-Verify Employer Search: when, the name
-- it searched, and what it found. `enrolled` and `not_enrolled` also stored an `everify` evidence row (source
-- `everify`, the search page and the record it matched); `unclear` stored no fact (several records, only a record
-- whose name is longer than the company's, or too many rows to read), so the row keeps its Check E-Verify link. One
-- row per company: Knock never looks a company up twice. A lookup the search refused writes no row here.
--
-- `everify_stop` is a New York day the search refused Knock (a 429, a 403, a challenge page, a server error or no
-- answer): no lookup is sent again that day.
CREATE TABLE everify_lookup (
  company_id INTEGER PRIMARY KEY REFERENCES company(company_id),
  looked_at  TEXT NOT NULL CHECK (looked_at IS strftime('%Y-%m-%dT%H:%M:%SZ', looked_at)),
  query      TEXT NOT NULL CHECK (length(query) > 0),
  result     TEXT NOT NULL CHECK (result IN ('enrolled','not_enrolled','unclear')),
  detail     TEXT NOT NULL DEFAULT '' -- in plain words: the record it matched, or why it is unclear
) STRICT;
CREATE INDEX everify_lookup_at ON everify_lookup(looked_at);

CREATE TABLE everify_stop (
  day        TEXT PRIMARY KEY CHECK (day IS date(day)),
  stopped_at TEXT NOT NULL CHECK (stopped_at IS strftime('%Y-%m-%dT%H:%M:%SZ', stopped_at)),
  why        TEXT NOT NULL DEFAULT ''
) STRICT;
