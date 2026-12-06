-- Run as bird_owner (NOT superuser) in database "bird", in one transaction, right after psql imported
-- data/bird/import/BIRD_dev.noowner.sql into schema public. Decisions S2-4, S2-9.
--
-- 1. Nobody but bird_ro (and the owner) may connect.
REVOKE ALL ON DATABASE bird FROM PUBLIC;
GRANT CONNECT ON DATABASE bird TO bird_ro;

-- 2. The 75 BIRD tables move from public to schema bird: the guard never allows schema public (G07).
--    PostgreSQL 15+ makes public owned by pg_database_owner, whose member here is bird_owner.
ALTER SCHEMA public RENAME TO bird;
REVOKE ALL ON SCHEMA bird FROM PUBLIC;
GRANT USAGE ON SCHEMA bird TO bird_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA bird TO bird_ro;

-- An empty public schema again, usable by nobody else.
CREATE SCHEMA public;
REVOKE ALL ON SCHEMA public FROM PUBLIC;

-- 3. Gold SQL is unqualified (FROM frpm ...): every connection to bird resolves names in schema bird.
--    The executor also sets SET LOCAL search_path = bird per transaction.
ALTER DATABASE bird SET search_path = bird;

-- 4. Marker read by setup_bird.py on re-runs.
COMMENT ON DATABASE bird IS 'data_agent: BIRD mini-dev imported (post-import done)';
