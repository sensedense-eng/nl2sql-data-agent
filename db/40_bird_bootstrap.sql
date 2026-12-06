-- Superuser action 1 of 3 (decision S2-9): create the import account bird_owner.
-- Run as superuser in database "postgres" by scripts/setup_bird.py, only while database "bird" does
-- not exist yet. setup_bird.py then sets bird_owner's password (SCRAM verifier, value only in .env)
-- and runs superuser action 2: CREATE DATABASE bird OWNER bird_owner (cannot run inside this file).
-- Action 3, after import and verification, is 42_bird_finalize.sql.
--
-- bird_owner is an ordinary account: it owns database "bird" and the imported tables, nothing else.
-- INHERIT (unlike the agent accounts): bird_owner has no granted memberships, but as database owner it
-- acts through the implicit pg_database_owner role, which owns schema public in PostgreSQL 15+.

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'bird_owner') THEN
    CREATE ROLE bird_owner LOGIN;
  END IF;
END
$$;

ALTER ROLE bird_owner LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    CONNECTION LIMIT 2;
