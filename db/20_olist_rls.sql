-- Run in database "olist" as olist_owner, after 11_olist_post_load.sql.
-- Layer 2 (privileges) and layer 3 (row-level security).

-- Nothing in public; query accounts only see schema olist.
REVOKE ALL ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA olist  FROM PUBLIC;
GRANT USAGE ON SCHEMA olist TO agent_hq, agent_sp, agent_rj;
GRANT SELECT ON ALL TABLES IN SCHEMA olist TO agent_hq, agent_sp, agent_rj;
-- Test-only: same privileges as an agent but deliberately NO policy below, so the
-- protected tables must return 0 rows for it (RLS default deny).
GRANT USAGE ON SCHEMA olist TO agent_nopolicy;
GRANT SELECT ON ALL TABLES IN SCHEMA olist TO agent_nopolicy;
-- No INSERT/UPDATE/DELETE/TRUNCATE/REFERENCES/TRIGGER is granted to anyone but the owner.

-- Role -> visible states mapping. Not readable by query accounts.
CREATE SCHEMA sec;
REVOKE ALL ON SCHEMA sec FROM PUBLIC;
GRANT USAGE ON SCHEMA sec TO agent_sp, agent_rj;   -- needed to call sec.allowed_states()

CREATE TABLE sec.role_scope (
    role_name name NOT NULL,
    state     text NOT NULL,
    PRIMARY KEY (role_name, state)
);
INSERT INTO sec.role_scope VALUES ('agent_sp', 'SP'), ('agent_rj', 'RJ');

-- SECURITY DEFINER so callers need no access to sec.role_scope. Takes no arguments.
-- Uses session_user, NOT current_user: inside a SECURITY DEFINER function current_user is the
-- function owner (olist_owner), which would match no row and hide everything (found by
-- scripts/rls_smoke.py on 2026-12-05). session_user is the login account, which is also the
-- business role here, and cannot be changed by SET ROLE / set_config('role').
--
-- !! DEPENDENCY: this is only correct with ONE LOGIN ACCOUNT PER BUSINESS ROLE.
-- !! If the app ever switches to a shared login + SET ROLE agent_sp, session_user stays the
-- !! shared account, sec.role_scope matches nothing, and the scoping breaks (with a shared
-- !! account that is a member of every role, SET ROLE also becomes an escalation path).
-- !! Guarded by tests/integration/test_rls.py (no memberships, SET ROLE refused).
CREATE FUNCTION sec.allowed_states() RETURNS text[]
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = sec, pg_temp
AS $$ SELECT coalesce(array_agg(state), '{}') FROM sec.role_scope WHERE role_name = session_user $$;
REVOKE ALL ON FUNCTION sec.allowed_states() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sec.allowed_states() TO agent_sp, agent_rj;

-- RLS on the tables that carry customer data. Default deny: a role with no policy sees 0 rows.
-- FORCE makes the policies apply to the table owner too. Dimension tables
-- (products, sellers, geolocation, product_category_name_translation) are not restricted (D6).
ALTER TABLE olist.customers      ENABLE ROW LEVEL SECURITY;
ALTER TABLE olist.customers      FORCE  ROW LEVEL SECURITY;
ALTER TABLE olist.orders         ENABLE ROW LEVEL SECURITY;
ALTER TABLE olist.orders         FORCE  ROW LEVEL SECURITY;
ALTER TABLE olist.order_items    ENABLE ROW LEVEL SECURITY;
ALTER TABLE olist.order_items    FORCE  ROW LEVEL SECURITY;
ALTER TABLE olist.order_payments ENABLE ROW LEVEL SECURITY;
ALTER TABLE olist.order_payments FORCE  ROW LEVEL SECURITY;
ALTER TABLE olist.order_reviews  ENABLE ROW LEVEL SECURITY;
ALTER TABLE olist.order_reviews  FORCE  ROW LEVEL SECURITY;

CREATE POLICY p_hq     ON olist.customers      FOR SELECT TO agent_hq USING (true);
CREATE POLICY p_region ON olist.customers      FOR SELECT TO agent_sp, agent_rj
    USING (customer_state = ANY (sec.allowed_states()));

CREATE POLICY p_hq     ON olist.orders         FOR SELECT TO agent_hq USING (true);
CREATE POLICY p_region ON olist.orders         FOR SELECT TO agent_sp, agent_rj
    USING (customer_state = ANY (sec.allowed_states()));

CREATE POLICY p_hq     ON olist.order_items    FOR SELECT TO agent_hq USING (true);
CREATE POLICY p_region ON olist.order_items    FOR SELECT TO agent_sp, agent_rj
    USING (customer_state = ANY (sec.allowed_states()));

CREATE POLICY p_hq     ON olist.order_payments FOR SELECT TO agent_hq USING (true);
CREATE POLICY p_region ON olist.order_payments FOR SELECT TO agent_sp, agent_rj
    USING (customer_state = ANY (sec.allowed_states()));

CREATE POLICY p_hq     ON olist.order_reviews  FOR SELECT TO agent_hq USING (true);
CREATE POLICY p_region ON olist.order_reviews  FOR SELECT TO agent_sp, agent_rj
    USING (customer_state = ANY (sec.allowed_states()));
