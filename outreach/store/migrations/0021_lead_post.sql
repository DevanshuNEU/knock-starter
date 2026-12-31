-- 0021: founders' hiring posts for the Posts page (#341, #9 founder posts ruling 2026-11-30). 0001 to 0020 are never
-- edited. One row per post from DMtheFounder's free sample (`dmtf`, keyed by its role id) or an X post the owner
-- pasted (`x_clip`, keyed by the post id). A post is not a job: it never joins `posting`, `company_post` or the Jobs
-- list. `verdict` is `fit` (on the page) or `other` (under Other posts), with `why` in plain words; a pasted post is
-- always `fit` and carries any rule it fails in `warning`. `text_hash` finds a word-for-word copy of another author's
-- post (`copy_of`). `company_id` is a read-only domain match, never a company made from a post. `status` is his mark.
CREATE TABLE lead_post (
  id               INTEGER PRIMARY KEY,
  source           TEXT NOT NULL CHECK (source IN ('dmtf','x_clip')),
  source_key       TEXT NOT NULL CHECK (length(source_key) > 0),
  url              TEXT NOT NULL CHECK (url LIKE 'https://%'),
  post_url         TEXT CHECK (post_url IS NULL OR post_url LIKE 'https://%'),
  title            TEXT NOT NULL,
  text             TEXT NOT NULL,
  author_handle    TEXT,
  author_name      TEXT,
  author_role      TEXT,
  company_name     TEXT,
  company_website  TEXT,
  location         TEXT,
  role_category    TEXT,
  posted_at        TEXT CHECK (posted_at IS NULL OR posted_at IS strftime('%Y-%m-%dT%H:%M:%SZ', posted_at)),
  expires_at       TEXT CHECK (expires_at IS NULL OR expires_at IS strftime('%Y-%m-%dT%H:%M:%SZ', expires_at)),
  first_seen_at    TEXT NOT NULL CHECK (first_seen_at IS strftime('%Y-%m-%dT%H:%M:%SZ', first_seen_at)),
  verdict          TEXT NOT NULL CHECK (verdict IN ('fit','other')),
  why              TEXT NOT NULL,
  warning          TEXT NOT NULL DEFAULT '',
  text_hash        TEXT,
  copy_of          INTEGER REFERENCES lead_post(id),
  company_id       INTEGER REFERENCES company(company_id),
  status           TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','dm_sent','emailed','skipped')),
  status_at        TEXT CHECK (status_at IS NULL OR status_at IS strftime('%Y-%m-%dT%H:%M:%SZ', status_at)),
  CHECK ((status = 'new') = (status_at IS NULL)),
  UNIQUE (source, source_key)
) STRICT;

CREATE INDEX lead_post_hash ON lead_post(text_hash) WHERE text_hash IS NOT NULL;
CREATE INDEX lead_post_seen ON lead_post(first_seen_at);

-- The last poll of each source, so the Posts page can say when it last read and whether that read failed (error is
-- not empty). One row per source, replaced on every poll.
CREATE TABLE lead_poll (
  source  TEXT PRIMARY KEY CHECK (source IN ('dmtf')),
  at      TEXT NOT NULL CHECK (at IS strftime('%Y-%m-%dT%H:%M:%SZ', at)),
  ok      INTEGER NOT NULL CHECK (ok IN (0,1)),
  line    TEXT NOT NULL
) STRICT;
