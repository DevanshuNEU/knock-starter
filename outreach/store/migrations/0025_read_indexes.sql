-- 0025: three partial indexes for the job list's first load and the size lookup (Jobs and Outbox speed). Indexes only:
-- no table is rebuilt and no row changes, 0001 to 0024 are never edited.
-- decision_engineering: the current ruleset's engineering decisions (about 1 in 7) with every column the job list and
-- the staffing scan read, so both filter on the decision before they read a posting, and never read a decision row.
-- posting_open: the open postings with what the job list filters on (company, list time), so a closed posting or one
-- outside the time window costs one small index probe and never a read of its row.
-- decision_us_yes: the decisions read as US, so counting a company's open US postings (the big guess, the size
-- lookup) never reads a decision row.
CREATE INDEX decision_engineering ON decision(ruleset_version, posting_id, us, citizenship, eligibility, level_tier,
                                              level_state, level_ok, sponsorship, role, for_client)
  WHERE lane = 'engineering';
CREATE INDEX posting_open ON posting(posting_id, company_id, list_at, closed_at) WHERE closed_at IS NULL;
CREATE INDEX decision_us_yes ON decision(posting_id, ruleset_version) WHERE us = 'yes';
