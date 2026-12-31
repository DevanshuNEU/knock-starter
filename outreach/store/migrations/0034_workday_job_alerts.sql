-- 0034: Workday job alerts by email (his rule of Dec 21: nothing gets missed, late is fine). Cloudflare refuses
-- Knock's Workday reads from this Mac, so he signs up for each top board's own job alert in his browser, and Knock reads
-- the alert emails instead. 0001 to 0032 are never edited. New tables only, so no table is rebuilt.
--
-- `job_alert_setup` is his tick on the Needs you item "Set up job alerts": the board's alert is set (`set_at`), or he
-- took the tick back (`set_at` NULL, the row kept). One row per board.
--
-- `job_alert_mail` is every email the alert reader looked at, by its Message-ID, so it is read once: `parsed` (jobs
-- found), `unparsed` (a Workday job alert with no job Knock could read: shown as a count, never dropped) or
-- `not_alert` (Workday mail that is not an alert, such as an application receipt).
--
-- `job_alert_job` is one job an alert named, once per Workday tenant, site and requisition id (a later alert naming
-- it again changes nothing). `mail_id` is the first alert that named it (the evidence); `posting_id` the posting it
-- is, written by the alert reader (`new`) or already in the store (`known`). A job whose board Knock does not know
-- yet waits as `no_board`, with no board and no posting, and each run tries it again.
--
-- `job_alert_reader` is the reader's place in each mailbox: mail received up to `read_through_at` has been read.
CREATE TABLE job_alert_setup (
  board_id   INTEGER PRIMARY KEY REFERENCES board(board_id),
  set_at     TEXT CHECK (set_at IS strftime('%Y-%m-%dT%H:%M:%SZ', set_at)),
  updated_at TEXT NOT NULL CHECK (updated_at IS strftime('%Y-%m-%dT%H:%M:%SZ', updated_at))
) STRICT;

CREATE TABLE job_alert_mail (
  mail_id     TEXT PRIMARY KEY CHECK (length(mail_id) > 0),
  account     TEXT NOT NULL,
  received_at TEXT NOT NULL CHECK (received_at IS strftime('%Y-%m-%dT%H:%M:%SZ', received_at)),
  sender      TEXT NOT NULL DEFAULT '',
  subject     TEXT NOT NULL DEFAULT '',
  result      TEXT NOT NULL CHECK (result IN ('parsed','unparsed','not_alert')),
  jobs        INTEGER NOT NULL DEFAULT 0 CHECK (jobs >= 0),
  read_at     TEXT NOT NULL CHECK (read_at IS strftime('%Y-%m-%dT%H:%M:%SZ', read_at))
) STRICT;
CREATE INDEX job_alert_mail_result ON job_alert_mail(result, received_at);

CREATE TABLE job_alert_job (
  job_key    TEXT PRIMARY KEY CHECK (length(job_key) > 0), -- tenant/site/requisition id, lower case
  tenant     TEXT NOT NULL,
  token      TEXT NOT NULL, -- the board token the link names (`tenant.wdN/site`)
  req_id     TEXT NOT NULL CHECK (length(req_id) > 0),
  title      TEXT NOT NULL,
  location   TEXT NOT NULL DEFAULT '',
  url        TEXT NOT NULL,
  mail_id    TEXT NOT NULL REFERENCES job_alert_mail(mail_id),
  board_id   INTEGER REFERENCES board(board_id),
  posting_id INTEGER REFERENCES posting(posting_id),
  outcome    TEXT NOT NULL CHECK (outcome IN ('new','known','no_board')),
  seen_at    TEXT NOT NULL CHECK (seen_at IS strftime('%Y-%m-%dT%H:%M:%SZ', seen_at)),
  CHECK ((outcome = 'no_board') = (posting_id IS NULL))
) STRICT;
CREATE INDEX job_alert_job_posting ON job_alert_job(posting_id);
CREATE INDEX job_alert_job_waiting ON job_alert_job(outcome);

CREATE TABLE job_alert_reader (
  account      TEXT PRIMARY KEY,
  read_through_at TEXT CHECK (read_through_at IS strftime('%Y-%m-%dT%H:%M:%SZ', read_through_at)),
  last_run_at  TEXT CHECK (last_run_at IS strftime('%Y-%m-%dT%H:%M:%SZ', last_run_at)),
  last_ok_at   TEXT CHECK (last_ok_at IS strftime('%Y-%m-%dT%H:%M:%SZ', last_ok_at)),
  last_error   TEXT NOT NULL DEFAULT ''
) STRICT;
