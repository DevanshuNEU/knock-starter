-- 0038: the address an approval was given for (#9 audit and security fixes ruling, 2026-12-29). 0001 to 0037 are never
-- edited. ADD COLUMN keeps every row, index and trigger as it is (no table rebuild).
--
-- `approved_to` is the person's address when he approved the email. The sender compares it with the address on record
-- right before a send, and an approved email without it, or with another one, goes back to drafts instead.
ALTER TABLE message ADD COLUMN approved_to TEXT;

-- Emails approved before this: the address on record, but only where the event log shows no change to it since the
-- approval. Every write of an address leaves an event on the person whose detail names `email` (added, updated, edited,
-- email_bounced), but the importer's and a clean-up's, which name no field and so count as a change.
UPDATE message SET approved_to = (
  SELECT p.email FROM touch t JOIN person p ON p.person_id = t.person_id
  WHERE t.touch_id = message.touch_id AND NOT EXISTS (
    SELECT 1 FROM event e WHERE e.entity = 'person' AND e.entity_id = p.person_id
      AND (e.at >= message.approved_at OR e.recorded_at >= message.approved_at)
      AND (json_type(e.detail, '$.email') IS NOT NULL OR e.kind IN ('imported', 'people_cleared'))))
WHERE approved_at IS NOT NULL AND state IN ('approved', 'sending', 'send_unknown', 'failed');

-- The rest go back to drafts with the reason, for a new approval.
INSERT INTO event(at, recorded_at, entity, entity_id, company_id, kind, actor, detail, idempotency_key)
SELECT strftime('%Y-%m-%dT%H:%M:%SZ', 'now'), strftime('%Y-%m-%dT%H:%M:%SZ', 'now'), 'message', m.message_id,
  p.company_id, 'send_blocked', 'system',
  json_object('codes', json_array('address_changed'), 'seq', m.seq, 'revision', m.revision + 1, 'approved_to', NULL),
  'send_blocked:' || m.message_id || ':' || (m.revision + 1)
FROM message m JOIN touch t ON t.touch_id = m.touch_id JOIN person p ON p.person_id = t.person_id
WHERE m.state = 'approved' AND m.approved_to IS NULL;
UPDATE message SET state = 'drafted', priority = 'normal', urgent_at = NULL, revision = revision + 1,
  updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),
  checks = (SELECT json_group_array(json(c.value)) FROM (
    SELECT json_object('code', 'address_changed', 'severity', 'warn', 'title', 'Address changed after you approved',
      'detail', 'Their address changed after you approved this email, so it did not go out. Check the address above, '
        || 'then approve it again.', 'fix', NULL, 'spans', json_array()) AS value
    UNION ALL SELECT value FROM json_each(message.checks)) c)
WHERE state = 'approved' AND approved_to IS NULL;
