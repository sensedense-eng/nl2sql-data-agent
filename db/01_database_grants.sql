-- Run as superuser in database "postgres", after setup_db.py has created the databases:
--   olist      OWNER olist_owner  TEMPLATE template0 ENCODING 'UTF8' LOCALE 'C'
--   agent_meta OWNER meta_rw      TEMPLATE template0 ENCODING 'UTF8' LOCALE 'C'

REVOKE ALL ON DATABASE olist      FROM PUBLIC;
REVOKE ALL ON DATABASE agent_meta FROM PUBLIC;

GRANT CONNECT ON DATABASE olist TO agent_hq, agent_sp, agent_rj;
GRANT CONNECT ON DATABASE olist TO agent_nopolicy;   -- test-only (default-deny check)
GRANT CONNECT ON DATABASE agent_meta TO meta_rw;
-- No TEMP privilege for anyone but the owners.
