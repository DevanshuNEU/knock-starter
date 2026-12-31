-- 0033: a job board that moved asks him for the new link (Dec 22, his words: "if the job boards aren't working then
-- let me know. Just add them to the Needs You page"). 0001 to 0032 are never edited. One new review kind,
-- `board_moved`: one item per company whose board address is gone (a 404, a redirect off the board, a token the site
-- no longer knows), raised by the Needs-you sweep from the board health read, answered with a new careers link, "stopped
-- hiring or closed", or "not now". A board item, so it names the board (the company's first dead board).
--
-- SQLite cannot change a CHECK in place, so `review_item` is rebuilt: new table, copy, drop, rename, then its indexes
-- again, word for word. No table refers to review_item, so foreign keys stay on. The columns keep their order.
CREATE TABLE review_item_new (
  review_id       INTEGER PRIMARY KEY,
  kind            TEXT NOT NULL CHECK (kind IN ('board_unreadable','board_empty','sponsorship_unclear',
                                                'size_unknown','size_guess','domain_missing','flagged',
                                                'merge_candidate','reader_disagrees','careers_changed',
                                                'size_check','board_moved')),
  company_id      INTEGER NOT NULL REFERENCES company(company_id),
  board_id        INTEGER REFERENCES board(board_id),
  posting_id      INTEGER REFERENCES posting(posting_id),
  person_id       INTEGER REFERENCES person(person_id),
  reason          TEXT NOT NULL CHECK (length(trim(reason)) > 0),
  evidence_key    TEXT NOT NULL,
  raised_by       TEXT NOT NULL CHECK (raised_by IN ('crawler','rules','daily_list','sender','claude','import',
                                                     'source','reader','ranker')),
  state           TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open','resolved')),
  -- cleared: the condition went away by itself (the board read ok again, new evidence arrived).
  resolution      TEXT CHECK (resolution IN ('marked_ok','marked_no_go','field_edited','cleared')),
  resolution_note TEXT NOT NULL DEFAULT '',
  created_at      TEXT NOT NULL CHECK (created_at IS strftime('%Y-%m-%dT%H:%M:%SZ', created_at)),
  resolved_at     TEXT CHECK (resolved_at IS strftime('%Y-%m-%dT%H:%M:%SZ', resolved_at)),
  revision        INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
  CHECK ((state = 'resolved') = (resolution IS NOT NULL)),
  CHECK ((state = 'resolved') = (resolved_at IS NOT NULL)),
  CHECK (kind NOT IN ('board_unreadable','board_empty','board_moved') OR board_id IS NOT NULL),
  CHECK (kind NOT IN ('sponsorship_unclear','reader_disagrees') OR posting_id IS NOT NULL)
) STRICT;

INSERT INTO review_item_new(review_id, kind, company_id, board_id, posting_id, person_id, reason, evidence_key,
                            raised_by, state, resolution, resolution_note, created_at, resolved_at, revision)
  SELECT review_id, kind, company_id, board_id, posting_id, person_id, reason, evidence_key,
         raised_by, state, resolution, resolution_note, created_at, resolved_at, revision FROM review_item;
DROP TABLE review_item;
ALTER TABLE review_item_new RENAME TO review_item;
-- Raising the same item on the same evidence again is a no-op, so a resolved item stays resolved
-- until the evidence (and so evidence_key) changes (#16).
CREATE UNIQUE INDEX review_item_once ON review_item(kind, company_id, ifnull(board_id, 0),
  ifnull(posting_id, 0), ifnull(person_id, 0), evidence_key);
CREATE INDEX review_item_open ON review_item(state, created_at);
CREATE INDEX review_item_company ON review_item(company_id, state);
CREATE INDEX review_item_board   ON review_item(board_id)   WHERE board_id   IS NOT NULL;
CREATE INDEX review_item_posting ON review_item(posting_id) WHERE posting_id IS NOT NULL;
