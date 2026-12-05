-- Run as superuser in database "postgres".
-- Creates roles WITHOUT passwords; scripts/setup_db.py sets SCRAM verifiers separately,
-- so no password ever appears in this file, in the repo, or in server statement logs.

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'olist_owner') THEN
    CREATE ROLE olist_owner NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_hq') THEN
    CREATE ROLE agent_hq LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_sp') THEN
    CREATE ROLE agent_sp LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_rj') THEN
    CREATE ROLE agent_rj LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'meta_rw') THEN
    CREATE ROLE meta_rw LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'bird_ro') THEN
    CREATE ROLE bird_ro LOGIN;
  END IF;
  -- TEST-ONLY account: SELECT on olist but no RLS policy, used to prove default-deny.
  -- Never part of the application's role mapping (enforced by tests).
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_nopolicy') THEN
    CREATE ROLE agent_nopolicy LOGIN;
  END IF;
END
$$;

-- Re-assert attributes on every run (idempotent, also repairs drift).
ALTER ROLE olist_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

ALTER ROLE agent_hq LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 10;
ALTER ROLE agent_sp LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 10;
ALTER ROLE agent_rj LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 10;
ALTER ROLE meta_rw  LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 20;
ALTER ROLE bird_ro  LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 10;
ALTER ROLE agent_nopolicy LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 5;

ALTER ROLE agent_nopolicy SET default_transaction_read_only = on;
ALTER ROLE agent_nopolicy SET statement_timeout = '5s';
ALTER ROLE agent_nopolicy SET lock_timeout = '1s';
ALTER ROLE agent_nopolicy SET idle_in_transaction_session_timeout = '10s';
ALTER ROLE agent_nopolicy SET search_path = olist;

-- Query accounts: read-only by default, bounded runtime.
ALTER ROLE agent_hq SET default_transaction_read_only = on;
ALTER ROLE agent_hq SET statement_timeout = '5s';
ALTER ROLE agent_hq SET lock_timeout = '1s';
ALTER ROLE agent_hq SET idle_in_transaction_session_timeout = '10s';
ALTER ROLE agent_hq SET search_path = olist;

ALTER ROLE agent_sp SET default_transaction_read_only = on;
ALTER ROLE agent_sp SET statement_timeout = '5s';
ALTER ROLE agent_sp SET lock_timeout = '1s';
ALTER ROLE agent_sp SET idle_in_transaction_session_timeout = '10s';
ALTER ROLE agent_sp SET search_path = olist;

ALTER ROLE agent_rj SET default_transaction_read_only = on;
ALTER ROLE agent_rj SET statement_timeout = '5s';
ALTER ROLE agent_rj SET lock_timeout = '1s';
ALTER ROLE agent_rj SET idle_in_transaction_session_timeout = '10s';
ALTER ROLE agent_rj SET search_path = olist;

-- Evaluation account (database "bird" is created in stage 2).
ALTER ROLE bird_ro SET default_transaction_read_only = on;
ALTER ROLE bird_ro SET statement_timeout = '30s';
ALTER ROLE bird_ro SET lock_timeout = '1s';
ALTER ROLE bird_ro SET idle_in_transaction_session_timeout = '60s';

-- meta_rw writes traces/cache/eval results; no read-only default.
ALTER ROLE meta_rw SET statement_timeout = '30s';
ALTER ROLE meta_rw SET search_path = meta;
