"""Create database "bird" and import BIRD mini-dev without importing as superuser.

Run through scripts/setup_bird.ps1 (it prompts for the superuser password and exposes it to this
process only via PGPASSWORD). `python scripts/setup_bird.py --verify` needs no superuser: it checks
an existing import as bird_ro.

The superuser does exactly three things (decision S2-9), each only when still needed:
  1. db/40_bird_bootstrap.sql: create the ordinary account bird_owner (password: SCRAM verifier;
     the value is generated here and written only to the git-ignored .env as BIRD_OWNER_PASSWORD);
  2. CREATE DATABASE bird OWNER bird_owner;
  3. db/42_bird_finalize.sql: ALTER ROLE bird_owner NOLOGIN, after the import is verified.
Everything else runs as bird_owner:
  - psql -X -v ON_ERROR_STOP=1 --single-transaction -f data/bird/import/BIRD_dev.noowner.sql
    (the copy made and checked by prepare_bird_dump.py; its sha256 is checked against the lock first);
  - db/41_bird_post_import.sql: rename public -> bird, grants for bird_ro, search_path, marker.
Then the import is verified (row counts against the lock, bird_ro privileges, timeouts).

Re-runs continue where a previous run stopped; nothing is ever dropped:
  database missing                          -> actions 1 + 2, import, post-import
  database exists, schema public empty      -> import, post-import   (a failed import rolls back)
  public holds the 75 tables, no marker     -> post-import
  marker present                            -> verify only
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import psycopg
from psycopg import sql

from setup_db import DB_DIR, ensure_passwords, env_value, read_env_lines, scram_verifier

from data_agent.bird.lock import BIRD_DIR, load_lock, verify

IMPORT_FILE = "import/BIRD_dev.noowner.sql"
MARKER = "data_agent: BIRD mini-dev imported (post-import done)"
OWNER, READER = "bird_owner", "bird_ro"
OWNER_KEY, READER_KEY = "BIRD_OWNER_PASSWORD", "BIRD_RO_PASSWORD"
DEFAULT_PSQL = r"C:\Program Files\PostgreSQL\16\bin\psql.exe"
# Accounts that must NOT be able to connect to bird (bird_owner may, as owner, until NOLOGIN).
NO_CONNECT = ["agent_hq", "agent_sp", "agent_rj", "meta_rw", "agent_nopolicy"]
READER_TIMEOUT_S = 30


def log(msg: str) -> None:
    print(f"[setup_bird] {msg}", flush=True)


class VerifyError(RuntimeError):
    pass


def expected_rows(lock: dict) -> dict[str, int]:
    """table name in schema bird -> rows, from the lock (prepare_bird_dump.py counted the COPY data)."""
    return {t.split(".", 1)[1].strip('"'): n for t, n in lock["import"]["copy_rows"].items()}


def find_psql(arg: str | None) -> str:
    for cand in (arg, shutil.which("psql"), DEFAULT_PSQL):
        if cand and Path(cand).exists():
            return cand
    raise SystemExit("psql not found; pass --psql <path to psql.exe>")


# ---------------------------------------------------------------- state
def database_state(conninfo: dict) -> str:
    """'missing' | 'exists' | 'done': whether database bird exists and carries the post-import marker.

    Read from pg_database in database "postgres"; the superuser never connects to bird.
    """
    with psycopg.connect(dbname="postgres", autocommit=True, **conninfo) as conn:
        row = conn.execute("SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = 'bird'"
                           ).fetchone()
    if row is None:
        return "missing"
    return "done" if row[0] == MARKER else "exists"


def import_state(owner: dict) -> str:
    """'empty' | 'imported': read as bird_owner (a failed psql import rolls back to empty)."""
    with psycopg.connect(**owner, autocommit=True) as conn:
        n = conn.execute("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'").fetchone()[0]
    return "imported" if n else "empty"


# ---------------------------------------------------------------- superuser actions
def superuser_bootstrap(conninfo: dict, owner_password: str) -> None:
    with psycopg.connect(dbname="postgres", autocommit=True, **conninfo) as conn, conn.cursor() as cur:
        cur.execute("SET log_statement = 'none'")
        log("superuser action 1/3: db/40_bird_bootstrap.sql (create bird_owner)")
        cur.execute((DB_DIR / "40_bird_bootstrap.sql").read_text(encoding="utf-8"))
        cur.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(
            sql.Identifier(OWNER), sql.Literal(scram_verifier(owner_password))))
        log("superuser action 2/3: CREATE DATABASE bird OWNER bird_owner")
        cur.execute("CREATE DATABASE bird OWNER bird_owner TEMPLATE template0 ENCODING 'UTF8' LOCALE 'C'")


def superuser_finalize(conninfo: dict) -> None:
    with psycopg.connect(dbname="postgres", autocommit=True, **conninfo) as conn:
        log("superuser action 3/3: db/42_bird_finalize.sql (bird_owner NOLOGIN)")
        conn.execute((DB_DIR / "42_bird_finalize.sql").read_text(encoding="utf-8"))


def is_superuser(conninfo: dict) -> bool:
    with psycopg.connect(dbname="postgres", autocommit=True, **conninfo) as conn:
        return conn.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user").fetchone()[0]


# ---------------------------------------------------------------- bird_owner steps
def owner_conninfo(host: str, port: int, password: str) -> dict:
    return dict(host=host, port=port, user=OWNER, password=password, dbname="bird")


def run_import(psql: str, path: Path, host: str, port: int, password: str) -> None:
    """psql as bird_owner; the superuser password is not in the child's environment."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PG")}
    env["PGPASSWORD"] = password  # bird_owner's, from .env
    env["PGCLIENTENCODING"] = "UTF8"
    cmd = [psql, "-X", "-q", "-v", "ON_ERROR_STOP=1", "--single-transaction", "-h", host, "-p", str(port),
           "-U", OWNER, "-d", "bird", "-o", os.devnull, "-f", str(path)]
    log(f"importing {path.name} as {OWNER} (psql -X ON_ERROR_STOP=1 --single-transaction) ...")
    t0 = time.time()
    r = subprocess.run(cmd, env=env)
    if r.returncode != 0:
        raise SystemExit(f"psql import failed (exit {r.returncode}); the transaction was rolled back")
    log(f"import committed in {time.time() - t0:.0f}s")


def post_import(owner: dict) -> None:
    with psycopg.connect(**owner) as conn, conn.cursor() as cur:
        cur.execute("SELECT current_user, (SELECT rolsuper FROM pg_roles WHERE rolname = current_user)")
        user, sup = cur.fetchone()
        if user != OWNER or sup:
            raise SystemExit(f"post-import must run as non-superuser {OWNER}, got {user} (superuser={sup})")
        log("db/41_bird_post_import.sql as bird_owner")
        cur.execute((DB_DIR / "41_bird_post_import.sql").read_text(encoding="utf-8"))
        conn.commit()
    with psycopg.connect(**owner, autocommit=True) as conn:
        conn.execute("ANALYZE")
    log("post-import committed; ANALYZE done")


# ---------------------------------------------------------------- verification (no superuser)
def verify_import(host: str, port: int, reader_pw: str, lock: dict, *, slow: bool = True) -> list[str]:
    """Checks as bird_ro plus catalog reads anyone may do. Returns lines of evidence; raises VerifyError."""
    rows = expected_rows(lock)
    out: list[str] = []
    problems: list[str] = []
    with psycopg.connect(host=host, port=port, user=READER, password=reader_pw, dbname="bird",
                         autocommit=True) as conn:
        cur = conn.cursor()
        sp = cur.execute("SHOW search_path").fetchone()[0]
        if sp != "bird":
            problems.append(f"search_path is {sp!r}, expected 'bird'")
        tables = dict(cur.execute("SELECT tablename, tableowner FROM pg_tables WHERE schemaname = 'bird'"
                                  ).fetchall())
        if set(tables) != set(rows):
            problems.append(f"tables in schema bird differ from the lock: {sorted(set(tables) ^ set(rows))}")
        bad_owner = {t: o for t, o in tables.items() if o != OWNER}
        if bad_owner:
            problems.append(f"tables not owned by {OWNER}: {bad_owner}")
        n_public = cur.execute("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                               "WHERE n.nspname = 'public'").fetchone()[0]
        if n_public:
            problems.append(f"schema public is not empty ({n_public} relations)")
        mismatched = {}
        for t in sorted(rows):
            got = cur.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(t))).fetchone()[0]
            if got != rows[t]:
                mismatched[t] = (got, rows[t])
        if mismatched:
            problems.append(f"row counts differ from the dump: {mismatched}")
        out.append(f"bird_ro reads {len(tables)} tables in schema bird, {sum(rows.values())} rows, "
                   f"all counts equal to the dump's COPY data; search_path = {sp}")

        t = sql.Identifier(min(rows)).as_string(conn)     # any table of the import (CI: the fixture's)
        must_fail = {
            "INSERT": f"INSERT INTO {t} DEFAULT VALUES",
            "UPDATE": f"UPDATE {t} SET ctid = ctid",
            "DELETE": f"DELETE FROM {t}",
            "TRUNCATE": f"TRUNCATE {t}",
            "CREATE TABLE in bird": "CREATE TABLE bird.x (a int)",
            "CREATE TABLE in public": "CREATE TABLE public.x (a int)",
            "CREATE TEMP TABLE": "CREATE TEMP TABLE x (a int)",
            "read-only off then write": f"SET default_transaction_read_only = off; INSERT INTO {t} DEFAULT VALUES",
            "pg_read_file": "SELECT pg_read_file('postgresql.conf')",
            "pg_authid": "SELECT rolpassword FROM pg_authid",
            "COPY TO file": f"COPY {t} TO 'C:/Windows/Temp/x.csv'",
        }
        failed_ok = []
        for name, stmt in must_fail.items():
            try:
                cur.execute(stmt)
                problems.append(f"bird_ro could {name}")
            except psycopg.Error:
                failed_ok.append(name)
        cur.execute("RESET default_transaction_read_only")
        out.append(f"bird_ro refused: {', '.join(failed_ok)}")
        if slow:
            t0 = time.time()
            try:
                cur.execute(f"SELECT pg_sleep({READER_TIMEOUT_S + 5})")
                problems.append("pg_sleep was not cancelled")
            except psycopg.errors.QueryCanceled:
                el = time.time() - t0
                if not READER_TIMEOUT_S - 1 <= el <= READER_TIMEOUT_S + 3:
                    problems.append(f"statement_timeout fired after {el:.1f}s")
                out.append(f"bird_ro pg_sleep({READER_TIMEOUT_S + 5}) cancelled after {el:.1f}s")

        for role in NO_CONNECT:
            if cur.execute("SELECT has_database_privilege(%s, 'bird', 'CONNECT')", (role,)).fetchone()[0]:
                problems.append(f"{role} can connect to bird")
        for db in ("olist", "agent_meta"):
            if cur.execute("SELECT has_database_privilege(%s, %s, 'CONNECT')", (READER, db)).fetchone()[0]:
                problems.append(f"bird_ro can connect to {db}")
        public_acl = cur.execute("SELECT count(*) FROM pg_database d, aclexplode(d.datacl) a "
                                 "WHERE d.datname = 'bird' AND a.grantee = 0").fetchone()[0]
        if public_acl:
            problems.append("PUBLIC has privileges on database bird")
        out.append(f"CONNECT bird: only {OWNER} and {READER}; {', '.join(NO_CONNECT)} refused; "
                   f"bird_ro cannot connect to olist/agent_meta; no PUBLIC privileges")
        attrs = cur.execute("SELECT rolsuper, rolcreatedb, rolcreaterole, rolbypassrls, rolcanlogin "
                            "FROM pg_roles WHERE rolname = %s", (OWNER,)).fetchone()
        if any(attrs[:4]):
            problems.append(f"{OWNER} has elevated attributes {attrs}")
        out.append(f"{OWNER}: superuser/createdb/createrole/bypassrls all false; can login = {attrs[4]}")
    if problems:
        raise VerifyError("; ".join(problems))
    return out


def owner_can_login(conninfo: dict) -> bool:
    with psycopg.connect(dbname="postgres", autocommit=True, **conninfo) as conn:
        return conn.execute("SELECT rolcanlogin FROM pg_roles WHERE rolname = %s", (OWNER,)).fetchone()[0]


# ---------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", default=os.environ.get("PGHOST", "localhost"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PGPORT", "5432")))
    ap.add_argument("--superuser", default=os.environ.get("PGUSER", "postgres"))
    ap.add_argument("--psql", default=None)
    ap.add_argument("--verify", action="store_true", help="only verify an existing import (no superuser)")
    ap.add_argument("--no-slow", action="store_true", help="skip the 35 s statement_timeout check")
    args = ap.parse_args()

    lock = load_lock()
    reader_pw = env_value(read_env_lines(), READER_KEY)
    if not reader_pw:
        log(f"{READER_KEY} missing in .env; run scripts/setup_db.ps1 first")
        return 2

    if args.verify:
        for line in verify_import(args.host, args.port, reader_pw, lock, slow=not args.no_slow):
            log(line)
        log("verify OK")
        return 0

    if not os.environ.get("PGPASSWORD"):
        log("PGPASSWORD is not set; run scripts/setup_bird.ps1, which prompts for it.")
        return 2
    # Preflight before any change on the server.
    psql = find_psql(args.psql)
    dump = verify(IMPORT_FILE, lock=lock)
    log(f"{IMPORT_FILE} matches the lock (sha256 {lock['files'][IMPORT_FILE]['sha256'][:12]}...); psql: {psql}")
    su = dict(host=args.host, port=args.port, user=args.superuser)
    if not is_superuser(su):
        log(f"{args.superuser} is not a superuser")
        return 2

    state = database_state(su)
    log(f"database bird: {state}")
    owner_pw = ensure_passwords({OWNER: OWNER_KEY})[OWNER]
    owner = owner_conninfo(args.host, args.port, owner_pw)
    if state == "missing":
        superuser_bootstrap(su, owner_pw)
        state = "empty"
    elif state == "exists":
        if not owner_can_login(su):
            log(f"{OWNER} is NOLOGIN but the import is unfinished; re-enabling login is your decision. Stopping.")
            return 3
        state = import_state(owner)
        log(f"schema public: {state}")
    if state == "empty":
        run_import(psql, dump, args.host, args.port, owner_pw)
        state = "imported"
    if state == "imported":
        post_import(owner)

    for line in verify_import(args.host, args.port, reader_pw, lock, slow=not args.no_slow):
        log(line)
    if owner_can_login(su):
        superuser_finalize(su)
    if owner_can_login(su):
        raise SystemExit(f"{OWNER} can still log in")
    log(f"{OWNER} is NOLOGIN; done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
