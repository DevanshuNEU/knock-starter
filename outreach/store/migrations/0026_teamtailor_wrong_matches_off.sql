-- 0026: five Teamtailor boards that were never these companies' boards stop being read (2026-12-21, his call after
-- #373). Atlassian, Intel, Quora, DuckDuckGo and Ellipsis came from stapply name matches; <token>.teamtailor.com
-- answers 404 for each, so the companies are not on Teamtailor. 0001 to 0025 are never edited. Each board gets
-- active = 0 and one board event that says why; no row is deleted, and its read state and postings stay as they are.
-- Only active teamtailor boards with these tokens change: a store without them, or a second run, changes nothing.
CREATE TEMP TABLE teamtailor_wrong_match AS
  SELECT board_id, company_id, token FROM board
  WHERE ats = 'teamtailor' AND active = 1 AND token IN ('atlassian', 'intel', 'quora', 'duckduckgo', 'ellipsis');

UPDATE board SET active = 0 WHERE board_id IN (SELECT board_id FROM teamtailor_wrong_match);

INSERT INTO event(at, recorded_at, entity, entity_id, company_id, kind, actor, detail, idempotency_key)
  SELECT strftime('%Y-%m-%dT%H:%M:%SZ', 'now'), strftime('%Y-%m-%dT%H:%M:%SZ', 'now'), 'board', board_id,
         company_id, 'board_detached', 'system',
         json_object('why', 'wrong board match: ' || token || '.teamtailor.com answers 404, the company is not on '
                            || 'Teamtailor (stapply name match)', 'decided', 'owner 2026-12-21, after #373'),
         'teamtailor_wrong_match:' || board_id
  FROM teamtailor_wrong_match;

DROP TABLE teamtailor_wrong_match;
