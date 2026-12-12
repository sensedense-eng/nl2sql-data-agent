"""Initialise PostgreSQL for data_agent: roles, databases, Olist data, RLS, meta schema.

Run through scripts/setup_db.ps1 on Windows (it prompts for the superuser password and
puts it in PGPASSWORD for this process only). In CI, PGPASSWORD comes from the job env.

Security properties:
- The superuser password is read by libpq from PGPASSWORD; this script never reads,
  prints or stores it.
- Low-privilege account passwords are generated here, written only to the git-ignored
  .env, and sent to the server as SCRAM-SHA-256 verifiers (never plaintext). The session
  also sets log_statement = 'none' while doing so.
- The Olist rebuild runs in one transaction: on any error the previous state is kept.
- olist_inj (security set only, design section 3.6) is a copy of olist (CREATE DATABASE ... TEMPLATE olist)
  plus eval/security/injection_seed.sql. It is rebuilt at the end of every run; --inj-only rebuilds just
  olist_inj from the existing olist (no CSV load). The copy needs no other session connected to olist.
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import hmac
import os
import secrets
import sys
import time
from pathlib import Path

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parent.parent
DB_DIR = ROOT / "db"
ENV_PATH = Path(os.environ.get("DATA_AGENT_ENV_FILE") or ROOT / ".env")   # Compose: a volume, not the image
ENV_EXAMPLE = ROOT / ".env.example"

LOGIN_ROLES = {  # role -> .env key
    "agent_hq": "AGENT_HQ_PASSWORD",
    "agent_sp": "AGENT_SP_PASSWORD",
    "agent_rj": "AGENT_RJ_PASSWORD",
    "meta_rw": "META_RW_PASSWORD",
    "bird_ro": "BIRD_RO_PASSWORD",
    "agent_nopolicy": "AGENT_NOPOLICY_PASSWORD",  # test-only, never in the app role mapping
}
DATABASES = {"olist": "olist_owner", "agent_meta": "meta_rw"}
INJ_DB = "olist_inj"   # copy of olist with injected reviews; same owner, same CONNECT grants as olist
INJ_SEED = ROOT / "eval" / "security" / "injection_seed.sql"

# table -> (csv file, columns in CSV order). Header is checked against this before COPY.
def data_dir() -> Path:
    """CSV directory: $DATA_AGENT_DATA_DIR (relative paths are taken from the repo root), else data/raw."""
    raw = os.environ.get("DATA_AGENT_DATA_DIR")
    if not raw:
        return ROOT / "data" / "raw"
    p = Path(raw)
    return p if p.is_absolute() else ROOT / p


OLIST_TABLES: dict[str, tuple[str, list[str]]] = {
    "customers": ("olist_customers_dataset.csv", [
        "customer_id", "customer_unique_id", "customer_zip_code_prefix",
        "customer_city", "customer_state"]),
    "geolocation": ("olist_geolocation_dataset.csv", [
        "geolocation_zip_code_prefix", "geolocation_lat", "geolocation_lng",
        "geolocation_city", "geolocation_state"]),
    "orders": ("olist_orders_dataset.csv", [
        "order_id", "customer_id", "order_status", "order_purchase_timestamp",
        "order_approved_at", "order_delivered_carrier_date",
        "order_delivered_customer_date", "order_estimated_delivery_date"]),
    "order_items": ("olist_order_items_dataset.csv", [
        "order_id", "order_item_id", "product_id", "seller_id",
        "shipping_limit_date", "price", "freight_value"]),
    "order_payments": ("olist_order_payments_dataset.csv", [
        "order_id", "payment_sequential", "payment_type",
        "payment_installments", "payment_value"]),
    "order_reviews": ("olist_order_reviews_dataset.csv", [
        "review_id", "order_id", "review_score", "review_comment_title",
        "review_comment_message", "review_creation_date", "review_answer_timestamp"]),
    "products": ("olist_products_dataset.csv", [
        "product_id", "product_category_name", "product_name_lenght",
        "product_description_lenght", "product_photos_qty", "product_weight_g",
        "product_length_cm", "product_height_cm", "product_width_cm"]),
    "sellers": ("olist_sellers_dataset.csv", [
        "seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"]),
    "product_category_name_translation": ("product_category_name_translation.csv", [
        "product_category_name", "product_category_name_english"]),
}
# FK order: parents before children.
LOAD_ORDER = ["customers", "products", "sellers", "product_category_name_translation",
              "geolocation", "orders", "order_items", "order_payments", "order_reviews"]


def log(msg: str) -> None:
    print(f"[setup_db] {msg}", flush=True)


# ---------------------------------------------------------------- .env handling
def read_env_lines() -> list[str]:
    src = ENV_PATH if ENV_PATH.exists() else ENV_EXAMPLE
    return src.read_text(encoding="utf-8").splitlines()


def env_value(lines: list[str], key: str) -> str:
    for line in lines:
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return ""


def ensure_passwords(roles: dict[str, str] = LOGIN_ROLES) -> dict[str, str]:
    """Reuse passwords already in .env, generate missing ones, write .env. Returns role->password.

    roles maps role -> .env key (default: this script's LOGIN_ROLES; setup_bird.py passes bird_owner).
    """
    lines = read_env_lines()
    # Add keys that are new in .env.example (with the example's non-secret default); never
    # overwrite a value that already exists in .env.
    for ex in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        if "=" in ex and not ex.lstrip().startswith("#"):
            key = ex.split("=", 1)[0].strip()
            if not any(line.startswith(f"{key}=") for line in lines):
                lines.append(ex)
    out: dict[str, str] = {}
    for role, key in roles.items():
        value = env_value(lines, key) or secrets.token_urlsafe(32)
        out[role] = value
        for i, line in enumerate(lines):
            if line.startswith(f"{key}="):
                lines[i] = f"{key}={value}"
                break
        else:
            lines.append(f"{key}={value}")
    tmp = ENV_PATH.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, ENV_PATH)
    return out


# ---------------------------------------------------------------- SCRAM
def scram_verifier(password: str, iterations: int = 4096) -> str:
    """PostgreSQL SCRAM-SHA-256 verifier, so the plaintext never reaches the server."""
    salt = os.urandom(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    client_key = hmac.new(salted, b"Client Key", "sha256").digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted, b"Server Key", "sha256").digest()
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored_key)}:{b64(server_key)}"


# ---------------------------------------------------------------- helpers
def run_sql_file(cur: psycopg.Cursor, name: str) -> None:
    log(f"running db/{name}")
    cur.execute((DB_DIR / name).read_text(encoding="utf-8"))


def check_header(path: Path, expected: list[str]) -> None:
    with path.open(newline="", encoding="utf-8-sig") as fh:
        header = next(csv.reader(fh))
    if header != expected:
        raise SystemExit(f"Unexpected header in {path.name}: {header}")


def copy_csv(cur: psycopg.Cursor, table: str, path: Path, columns: list[str]) -> int:
    stmt = sql.SQL("COPY olist.{} ({}) FROM STDIN WITH (FORMAT csv, HEADER true, ENCODING 'UTF8')").format(
        sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, columns)))
    with path.open("rb") as fh, cur.copy(stmt) as cp:
        while chunk := fh.read(1 << 20):
            cp.write(chunk)
    return cur.rowcount


EXPECTED_CONNECT = {  # role -> databases it may connect to (everything else must be False)
    "agent_hq": {"olist", INJ_DB}, "agent_sp": {"olist", INJ_DB}, "agent_rj": {"olist", INJ_DB},
    "meta_rw": {"agent_meta"}, "bird_ro": set(), "agent_nopolicy": {"olist"},
}


def verify_database_grants(cur: psycopg.Cursor) -> None:
    """Fail the setup if CONNECT privileges differ from EXPECTED_CONNECT or PUBLIC can connect."""
    problems = []
    for role, allowed in EXPECTED_CONNECT.items():
        for db in [*DATABASES, INJ_DB]:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db,))
            if cur.fetchone() is None:
                continue   # olist_inj before its first build
            cur.execute("SELECT has_database_privilege(%s, %s, 'CONNECT')", (role, db))
            got = cur.fetchone()[0]
            if got != (db in allowed):
                problems.append(f"{role} CONNECT {db} = {got}")
    cur.execute("""SELECT d.datname FROM pg_database d, aclexplode(d.datacl) a
                    WHERE d.datname = ANY(%s) AND a.grantee = 0""", ([*DATABASES, INJ_DB],))
    problems += [f"PUBLIC has privileges on {r[0]}" for r in cur.fetchall()]
    if problems:
        raise SystemExit("database grant check FAILED: " + "; ".join(problems))
    log("verified CONNECT grants: agents -> olist and olist_inj only, meta_rw -> agent_meta only, no PUBLIC")


BUMP_VERSION = ("INSERT INTO meta.data_version (dbname, version, loaded_at) VALUES (%s, 1, now()) "
                "ON CONFLICT (dbname) DO UPDATE SET version = meta.data_version.version + 1, loaded_at = now()")


def bump_data_version(conninfo: dict, dbname: str) -> None:
    """New data in dbname: bump meta.data_version so cached results of the old data are never served (U3)."""
    with psycopg.connect(dbname="agent_meta", **conninfo) as conn, conn.cursor() as cur:
        cur.execute("SET ROLE meta_rw")
        cur.execute("SELECT to_regclass('meta.data_version')")
        if cur.fetchone()[0] is None:
            log("meta.data_version missing (run scripts/migrate_meta.py); version not bumped")
            return
        cur.execute(BUMP_VERSION, (dbname,))
        cur.execute("RESET ROLE")
        conn.commit()
    log(f"meta.data_version bumped for {dbname}")


def build_inj(conninfo: dict) -> None:
    """Rebuild olist_inj as a copy of olist plus the injection seed (superuser connection)."""
    with psycopg.connect(dbname="postgres", autocommit=True, **conninfo) as conn, conn.cursor() as cur:
        cur.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(INJ_DB)))
        try:
            cur.execute(sql.SQL("CREATE DATABASE {} OWNER olist_owner TEMPLATE olist").format(sql.Identifier(INJ_DB)))
        except psycopg.errors.ObjectInUse as e:
            raise SystemExit(f"cannot copy olist to {INJ_DB}: another session is connected to olist "
                             f"(close psql / the app / running tests and retry): {e}") from None
        cur.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(INJ_DB)))
        cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO agent_hq, agent_sp, agent_rj").format(
            sql.Identifier(INJ_DB)))
        verify_database_grants(cur)
    with psycopg.connect(dbname=INJ_DB, **conninfo) as conn, conn.cursor() as cur:
        cur.execute(INJ_SEED.read_text(encoding="utf-8"))
        conn.commit()
    log(f"{INJ_DB}: copy of olist + {INJ_SEED.name} (12 injected reviews)")
    bump_data_version(conninfo, INJ_DB)


# ---------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", default=os.environ.get("PGHOST", "localhost"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PGPORT", "5432")))
    ap.add_argument("--superuser", default=os.environ.get("PGUSER", "postgres"))
    ap.add_argument("--data-dir", default=str(data_dir()), help="default: $DATA_AGENT_DATA_DIR or data/raw")
    ap.add_argument("--inj-only", action="store_true", help="only rebuild olist_inj from the existing olist")
    args = ap.parse_args()

    if not os.environ.get("PGPASSWORD"):
        log("PGPASSWORD is not set; run scripts/setup_db.ps1, which prompts for it.")
        return 2
    if args.inj_only:
        conninfo = dict(host=args.host, port=args.port, user=args.superuser)
        with psycopg.connect(dbname="postgres", **conninfo) as conn:
            if not conn.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user").fetchone()[0]:
                log(f"{args.superuser} is not a superuser")
                return 2
        build_inj(conninfo)
        return 0

    csv_dir = Path(args.data_dir)
    for table, (fname, cols) in OLIST_TABLES.items():
        p = csv_dir / fname
        if not p.exists():
            log(f"missing {p}")
            return 2
        check_header(p, cols)
    log(f"all 9 CSV headers OK in {csv_dir}")

    conninfo = dict(host=args.host, port=args.port, user=args.superuser)
    t0 = time.time()

    # 1. roles, passwords, databases (database "postgres", autocommit for CREATE DATABASE)
    with psycopg.connect(dbname="postgres", autocommit=True, **conninfo) as conn, conn.cursor() as cur:
        cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
        if not cur.fetchone()[0]:
            log(f"{args.superuser} is not a superuser")
            return 2
        cur.execute("SET log_statement = 'none'")
        run_sql_file(cur, "00_roles.sql")

        passwords = ensure_passwords()
        for role, pw in passwords.items():
            cur.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                sql.Identifier(role), sql.Literal(scram_verifier(pw))))
        log(f"set SCRAM passwords for {', '.join(passwords)}; values written to .env only")

        for db, owner in DATABASES.items():
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db,))
            if cur.fetchone():
                cur.execute(sql.SQL("ALTER DATABASE {} OWNER TO {}").format(
                    sql.Identifier(db), sql.Identifier(owner)))
                log(f"database {db} exists")
            else:
                cur.execute(sql.SQL(
                    "CREATE DATABASE {} OWNER {} TEMPLATE template0 ENCODING 'UTF8' LOCALE 'C'"
                ).format(sql.Identifier(db), sql.Identifier(owner)))
                log(f"created database {db}")
        # Always runs, whether the databases were just created or already existed.
        run_sql_file(cur, "01_database_grants.sql")
        verify_database_grants(cur)

    # 2. Olist: schema, COPY, post-load, RLS -- one transaction, as olist_owner
    with psycopg.connect(dbname="olist", **conninfo) as conn, conn.cursor() as cur:
        cur.execute("SET ROLE olist_owner")
        run_sql_file(cur, "10_olist_schema.sql")
        for table in LOAD_ORDER:
            fname, cols = OLIST_TABLES[table]
            t = time.time()
            n = copy_csv(cur, table, csv_dir / fname, cols)
            log(f"COPY olist.{table}: {n} rows ({time.time() - t:.1f}s)")
        run_sql_file(cur, "11_olist_post_load.sql")
        run_sql_file(cur, "20_olist_rls.sql")
        cur.execute("RESET ROLE")
        conn.commit()
    log("olist committed")

    # 3. meta schema (non-destructive), as meta_rw
    with psycopg.connect(dbname="agent_meta", **conninfo) as conn, conn.cursor() as cur:
        cur.execute("SET ROLE meta_rw")
        run_sql_file(cur, "30_meta_schema.sql")
        cur.execute("RESET ROLE")
        conn.commit()
    log("agent_meta committed")
    bump_data_version(conninfo, "olist")

    # 4. olist_inj: copy of olist + injected reviews (security set only)
    build_inj(conninfo)

    log(f"done in {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
