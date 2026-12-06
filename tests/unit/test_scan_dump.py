"""scan_dump: every dangerous class in an untrusted pg_dump is reported; COPY data is never parsed as SQL."""
from __future__ import annotations

import pytest

from scan_dump import scan

HEADER = """--
-- PostgreSQL database dump
--
SET statement_timeout = 0;
SET client_encoding = 'UTF8';
SELECT pg_catalog.set_config('search_path', '', false);
SET row_security = off;

CREATE TABLE public.t (
    id bigint,
    "Some Name" text
);


ALTER TABLE public.t OWNER TO xiaolongli;

CREATE SEQUENCE public.t_id_seq
    START WITH 1
    INCREMENT BY 1
    CACHE 1;

ALTER SEQUENCE public.t_id_seq OWNED BY public.t.id;

COPY public.t (id, "Some Name") FROM stdin;
1	alpha
2	beta
\\.

SELECT pg_catalog.setval('public.t_id_seq', 2, true);

ALTER TABLE ONLY public.t
    ADD CONSTRAINT t_pkey PRIMARY KEY (id);

CREATE UNIQUE INDEX idx_t ON public.t USING btree (id);
"""


def write(tmp_path, text: str):
    p = tmp_path / "dump.sql"
    p.write_bytes(text.encode("utf-8"))
    return p


def test_clean_dump_passes_and_counts(tmp_path):
    rep = scan(write(tmp_path, HEADER))
    assert rep.ok, rep.dangerous
    assert rep.owners == {"xiaolongli": 1}
    assert rep.copy_rows == {"public.t": 2}
    assert rep.counts["copy_stdin"] == 1 and rep.counts["create_table"] == 1 and rep.counts["setval"] == 1
    assert rep.counts["set_header"] == 3 and rep.counts["set_config_search_path_header"] == 1


DANGEROUS = [
    ("psql_meta", "\\! rm -rf /tmp/x"),
    ("psql_meta", "\\i /etc/passwd"),
    ("psql_meta", "\\copy public.t FROM '/tmp/x'"),
    ("psql_meta", "\\connect postgres"),
    ("psql_meta", "  \\o /tmp/out"),
    ("copy_other", "COPY public.t (id) FROM PROGRAM 'curl http://x';"),
    ("copy_other", "COPY public.t (id) FROM '/var/lib/postgresql/x.csv';"),
    ("copy_other", "COPY public.t TO '/tmp/leak.csv';"),
    ("copy_other", "COPY (SELECT 1) TO STDOUT;"),
    ("role", "CREATE ROLE evil LOGIN SUPERUSER;"),
    ("role", "ALTER USER postgres PASSWORD 'x';"),
    ("role", "DROP ROLE agent_hq;"),
    ("alter_system", "ALTER SYSTEM SET log_statement = 'all';"),
    ("extension", "CREATE EXTENSION IF NOT EXISTS dblink;"),
    ("function", "CREATE FUNCTION public.f() RETURNS int LANGUAGE sql AS 'select 1';"),
    ("function", "CREATE OR REPLACE PROCEDURE public.p() LANGUAGE plpgsql AS $$ BEGIN END $$;"),
    ("language", "CREATE LANGUAGE plpythonu;"),
    ("trigger_rule", "CREATE TRIGGER trg AFTER INSERT ON public.t FOR EACH ROW EXECUTE FUNCTION f();"),
    ("trigger_rule", "CREATE RULE r AS ON SELECT TO public.t DO INSTEAD SELECT 1;"),
    ("trigger_rule", "CREATE EVENT TRIGGER e ON ddl_command_start EXECUTE FUNCTION f();"),
    ("grant", "GRANT ALL ON SCHEMA public TO PUBLIC;"),
    ("revoke", "REVOKE ALL ON public.t FROM bird_ro;"),
    ("set_role", "SET ROLE postgres;"),
    ("set_role", "SET SESSION AUTHORIZATION postgres;"),
    ("do_block", "DO $$ BEGIN PERFORM 1; END $$;"),
    ("database", "CREATE DATABASE other;"),
    ("foreign", "CREATE SERVER s FOREIGN DATA WRAPPER postgres_fdw;"),
    ("load", "LOAD 'plugin';"),
    ("drop", "DROP TABLE public.t;"),
    ("security_definer", "    SECURITY DEFINER"),
    ("server_side_io", "SELECT pg_read_file('/etc/passwd');"),
    ("server_side_io", "SELECT lo_import('/etc/passwd');"),
    ("search_path", "SET search_path = evil, public;"),
    ("search_path", "SELECT pg_catalog.set_config('search_path', 'evil', false);"),
    ("set_other", "SET log_statement = 'none';"),
    ("two_statements_on_line", "CREATE TABLE public.u (\n);\nCREATE INDEX i ON public.t (id); GRANT ALL ON public.t TO x;"),
    ("unrecognized", "VACUUM FULL;"),
    ("unrecognized", "SELECT pg_sleep(100);"),
]


@pytest.mark.parametrize("category,stmt", DANGEROUS, ids=[f"{c}:{s[:30]}" for c, s in DANGEROUS])
def test_each_dangerous_class_is_reported(tmp_path, category, stmt):
    rep = scan(write(tmp_path, HEADER + stmt + "\n"))
    assert not rep.ok
    assert category in rep.dangerous, rep.dangerous


def test_same_text_inside_copy_data_is_not_reported(tmp_path):
    data = "\n".join(["3\t\\\\! rm -rf /", "4\tCREATE ROLE evil SUPERUSER;", "5\tGRANT ALL ON x TO y;",
                      "6\tCOPY t TO '/tmp/x';", "7\tSET ROLE postgres;", "8\tsearch_path"])
    text = HEADER.replace("2\tbeta\n", "2\tbeta\n" + data + "\n")
    rep = scan(write(tmp_path, text))
    assert rep.ok, rep.dangerous
    assert rep.copy_rows == {"public.t": 8}


def test_early_terminator_ends_data_so_following_lines_are_sql(tmp_path):
    """psql leaves COPY data at the first line that is exactly '\\.'; what follows is executed."""
    text = HEADER.replace("2\tbeta\n", "2\tbeta\n\\.\nCREATE ROLE evil SUPERUSER;\n")
    rep = scan(write(tmp_path, text))
    assert "role" in rep.dangerous


def test_backslash_dot_with_trailing_text_is_still_data(tmp_path):
    text = HEADER.replace("2\tbeta\n", "2\tbeta\n\\. \nCREATE ROLE evil SUPERUSER;\n")
    rep = scan(write(tmp_path, text))
    assert "role" not in rep.dangerous  # still inside COPY data, as psql would treat it


def test_file_ending_inside_copy_data_is_dangerous(tmp_path):
    rep = scan(write(tmp_path, "COPY public.t (id) FROM stdin;\n1\n2\n"))
    assert "eof_in_copy_data" in rep.dangerous


def test_crlf_line_endings_are_handled(tmp_path):
    rep = scan(write(tmp_path, HEADER.replace("\n", "\r\n")))
    assert rep.ok, rep.dangerous
    assert rep.copy_rows == {"public.t": 2}
