-- 0035: every Workday request, one row each (job plan step 3, the Workday canary and sweep, 2026-12-22). 0001 to 0034
-- are never edited. A new table only, so no table is rebuilt.
--
-- `workday_request` is one request Knock sent to a Workday data center (tenant.wdN.myworkdayjobs.com), from the tick,
-- the daily sitemap reader, the canary or the sweep: when (UTC), the data center, the answer's status (NULL when no
-- answer came) and Cloudflare's `cf-ray` and `cf-mitigated` headers, so the refusals can be read by data center and
-- hour of the day. The canary and sweep count their own rows for the weekly cap. Rows older than 180 days are dropped.
CREATE TABLE workday_request (
  request_id   INTEGER PRIMARY KEY,
  at           TEXT NOT NULL CHECK (at IS strftime('%Y-%m-%dT%H:%M:%SZ', at)),
  dc           TEXT NOT NULL CHECK (dc GLOB 'wd[0-9]*'),
  host         TEXT NOT NULL,
  method       TEXT NOT NULL CHECK (method IN ('GET','POST')),
  kind         TEXT NOT NULL CHECK (kind IN ('robots','sitemap','list','detail','page')),
  status       INTEGER,
  cf_ray       TEXT NOT NULL DEFAULT '',
  cf_mitigated TEXT NOT NULL DEFAULT '',
  who          TEXT NOT NULL CHECK (who IN ('crawler','workday_sitemap','careers_site','jobvite','canary','sweep')),
  error        TEXT NOT NULL DEFAULT ''
) STRICT;
CREATE INDEX workday_request_dc_at ON workday_request(dc, at);
CREATE INDEX workday_request_at ON workday_request(at);
