-- 0037: the sending order (#9 sending order ruling, 2026-12-28). 0001 to 0036 are never edited. Two new tables, so no
-- table is rebuilt.
--
-- `apollo_person` marks the people who came in with his Apollo list, so their first emails go after everybody else's.
-- It is per person, never per company: someone he adds later at one of those companies is not on it. The list was loaded
-- in three runs (2026-11-16, and the evening of 2026-12-27 New York time), each in minutes when nobody else was added,
-- so the moment a person was created says who is on it. A later load of a list like it adds its own rows.
CREATE TABLE apollo_person (
  person_id INTEGER PRIMARY KEY REFERENCES person(person_id)
) STRICT;
INSERT INTO apollo_person(person_id)
SELECT person_id FROM person
WHERE added_by = 'claude'
  AND (created_at BETWEEN '2026-11-16T23:10:00Z' AND '2026-11-16T23:12:59Z'
    OR created_at BETWEEN '2026-12-28T00:28:00Z' AND '2026-12-28T00:31:59Z'
    OR created_at BETWEEN '2026-12-28T02:25:00Z' AND '2026-12-28T02:25:59Z');

-- `fitting_company` holds each company with an open job that fits him, and how many. The crawler writes it whole at the
-- end of every tick (`outreach.pipeline.fitting`); the sender only reads it.
CREATE TABLE fitting_company (
  company_id INTEGER PRIMARY KEY REFERENCES company(company_id),
  jobs       INTEGER NOT NULL CHECK (jobs > 0)
) STRICT;
