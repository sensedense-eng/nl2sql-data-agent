"""Write the synthetic BIRD-shaped fixture used in CI: tests/fixtures/bird_mini/ (stage 2, task T12).

    python scripts/make_bird_mini.py            # (re)write the fixture files and its data_lock.json
    python scripts/make_bird_mini.py --check    # exit 1 if the committed files differ from a fresh build

Everything here is made up for the tests; nothing is taken from BIRD (no BIRD table, database, question
or value; tests/unit/test_bird_mini_fixture.py checks the names and hashes against the real lock).
The files mirror the layout the real loaders expect, so CI runs the same code path as the real import:
    dump/mini_dev.sql                      plain pg_dump-style SQL, objects owned by `fixture_author`
                                           (prepare_bird_dump.py removes those OWNER TO lines)
    questions.jsonl                        12 items, fields as in mini_dev_postgresql.jsonl
    minidev_2024/MINIDEV/dev_tables.json   db_id -> tables
    minidev_2024/MINIDEV/dev_databases/<db>/database_description/<table>.csv
    data_lock.json                         sizes and sha256 of the above, plus the prepared copy's
Two databases, six tables, a few dozen rows. Each item's gold SQL is chosen so that one EX rule of
bird_notes section 5 can be exercised with a crafted prediction (tests/integration/test_bird_mini.py);
item 10's gold fails on purpose (division by zero) to cover the gold_error exclusion.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "bird_mini"
OWNER = "fixture_author"
DUMP = "dump/mini_dev.sql"
QUESTIONS = "questions.jsonl"
DEV_TABLES = "minidev_2024/MINIDEV/dev_tables.json"
DESC = "minidev_2024/MINIDEV/dev_databases/{db}/database_description/{t}.csv"
IMPORT_FILE = "import/BIRD_dev.noowner.sql"

# table -> (db_id, [(column, type)], primary key, rows); None = NULL
TABLES: dict[str, tuple[str, list[tuple[str, str]], str, list[tuple]]] = {
    "patron": ("shop_mini", [("patron_id", "integer NOT NULL"), ("name", "text"), ("city", "text"),
                             ("vip", "boolean")], "patron_id", [
        (1, "Ada", "Lyon", True), (2, "Bram", "Lyon", True), (3, "Cleo", "Porto", False),
        (4, "Dirk", None, False), (5, "Esme", "Lyon, Rhone", False), (6, "Finn", "Oslo", True),
        (7, "Gaia", None, False), (8, "Hugo", "Porto", False)]),
    "sale": ("shop_mini", [("sale_id", "integer NOT NULL"), ("patron_id", "integer"), ("amount", "numeric(8,2)"),
                           ("weight", "double precision"), ("sold_on", "date")], "sale_id", [
        (1, 1, "120.50", 1.1, "2026-01-03"), (2, 1, "80.00", 0.2, "2026-01-09"), (3, 2, "15.25", 2.7, "2026-02-01"),
        (4, 3, "300.00", 0.1, "2026-02-14"), (5, 3, "42.10", 3.3, "2026-03-02"), (6, 5, "9.99", 0.7, "2026-03-15"),
        (7, 6, "250.00", 1.9, "2026-04-01"), (8, 8, "61.17", 0.4, "2026-04-20")]),
    "item_code": ("shop_mini", [("code", "text NOT NULL"), ("label", "text")], "code", [
        ("0042", "bolt"), ("0107", "nut"), ("1200", "washer"), ("0009", "pin")]),
    "club": ("league_mini", [("club_id", "integer NOT NULL"), ("club_name", "text"), ("founded", "integer")],
             "club_id", [(1, "North Owls", 1901), (2, "River Foxes", 1923), (3, "Hill Bears", 1950),
                         (4, "Lake Herons", 1988)]),
    "game": ("league_mini", [("game_id", "integer NOT NULL"), ("home_id", "integer"), ("away_id", "integer"),
                             ("home_goals", "integer"), ("away_goals", "integer"), ("played_on", "date")],
             "game_id", [(1, 1, 2, 2, 1, "2026-05-02"), (2, 3, 4, 0, 0, "2026-05-02"), (3, 2, 3, 1, 3, "2026-05-09"),
                         (4, 4, 1, 2, 2, "2026-05-09"), (5, 1, 3, 4, 0, "2026-05-16"), (6, 2, 4, 1, 1, "2026-05-16")]),
    "scorer": ("league_mini", [("scorer_id", "integer NOT NULL"), ("club_id", "integer"), ("scorer_name", "text"),
                               ("goals", "integer"), ("nickname", "text")], "scorer_id", [
        (1, 1, "Ivo", 4, "Ice"), (2, 1, "Jana", 2, None), (3, 2, "Kai", 3, None), (4, 3, "Lena", 3, "Lynx"),
        (5, 3, "Milo", 0, None), (6, 4, "Nora", 3, None), (7, 4, "Otto", 1, "Ox"), (8, 2, "Pia", 0, None)]),
}

# question_id order; evidence may be empty. Each comment names the EX rule the item serves.
ITEMS = [
    ("shop_mini", "simple", "How many patrons are VIP?", "VIP refers to vip = true",
     "SELECT COUNT(*) FROM patron WHERE vip"),                                   # 0 integer count
    ("shop_mini", "simple", "List the names of patrons in the city Lyon.", "",
     "SELECT name FROM patron WHERE city = 'Lyon' ORDER BY name"),             # 1 order / duplicates
    ("shop_mini", "moderate", "What is the average sale amount?", "",
     "SELECT AVG(amount) FROM sale"),                                            # 2 Decimal vs float
    ("shop_mini", "simple", "What is the total weight of all sales?", "",
     "SELECT SUM(weight) FROM sale"),                                            # 3 float
    ("shop_mini", "simple", "Give the name and city of patron 3.", "",
     "SELECT name, city FROM patron WHERE patron_id = 3"),                       # 4 column order
    ("shop_mini", "simple", "Is patron 2 a VIP?", "",
     "SELECT vip FROM patron WHERE patron_id = 2"),                              # 5 True == 1
    ("shop_mini", "moderate", "Which patrons have no city recorded? Give name and city.", "",
     "SELECT name, city FROM patron WHERE city IS NULL"),                        # 6 NULL == NULL
    ("shop_mini", "moderate", "Which sales were above 10000?", "",
     "SELECT sale_id FROM sale WHERE amount > 10000"),                           # 7 empty == empty
    ("league_mini", "moderate", "How many goals did the scorers of each club score in total?", "",
     "SELECT c.club_name, SUM(s.goals) FROM club AS c JOIN scorer AS s ON s.club_id = c.club_id "
     "GROUP BY c.club_name"),                                                    # 8 join + group
    ("league_mini", "simple", "How many games were played on 2026-05-09?", "",
     "SELECT COUNT(*) FROM game WHERE played_on = '2026-05-09'"),                # 9 date literal
    ("league_mini", "challenging", "How many scorers are there per home game of club 99?", "",
     "SELECT COUNT(*) / (SELECT COUNT(*) FROM game WHERE home_id = 99) FROM scorer"),
                                                                                 # 10 gold fails (division by zero)
    ("league_mini", "challenging", "What is the average number of goals per scorer, rounded to 2 decimals?", "",
     "SELECT ROUND(AVG(goals)::numeric, 2) FROM scorer"),                        # 11 Decimal('2.00') == Decimal('2.0')
]


def _copy_value(v: object) -> str:
    if v is None:
        return r"\N"
    if v is True:
        return "t"
    if v is False:
        return "f"
    return str(v)


def dump_sql() -> str:
    out = ["--", "-- Synthetic fixture in pg_dump plain format (scripts/make_bird_mini.py); not BIRD data", "--", "",
           "SET statement_timeout = 0;", "SET lock_timeout = 0;", "SET idle_in_transaction_session_timeout = 0;",
           "SET client_encoding = 'UTF8';", "SET standard_conforming_strings = on;",
           "SELECT pg_catalog.set_config('search_path', '', false);", "SET check_function_bodies = false;",
           "SET xmloption = content;", "SET client_min_messages = warning;", "SET row_security = off;", "",
           "SET default_tablespace = '';", "", "SET default_table_access_method = heap;", ""]
    for t, (_, cols, _, _) in TABLES.items():
        out += [f"CREATE TABLE public.{t} ("]
        out += [f"    {c} {typ}" + ("," if i < len(cols) - 1 else "") for i, (c, typ) in enumerate(cols)]
        out += [");", "", "", f"ALTER TABLE public.{t} OWNER TO {OWNER};", ""]
    for t, (_, cols, _, rows) in TABLES.items():
        out += [f"COPY public.{t} ({', '.join(c for c, _ in cols)}) FROM stdin;"]
        out += ["\t".join(_copy_value(v) for v in r) for r in rows]
        out += ["\\.", "", ""]
    for t, (_, _, pk, _) in TABLES.items():
        out += [f"ALTER TABLE ONLY public.{t}", f"    ADD CONSTRAINT {t}_pkey PRIMARY KEY ({pk});", ""]
    return "\n".join(out) + "\n"


def description_csv(t: str) -> str:
    _, cols, _, _ = TABLES[t]
    lines = ["original_column_name,column_name,column_description,data_format,value_description"]
    for c, typ in cols:
        readable = c.replace("_", " ")
        lines.append(f"{c},{readable},the {readable} of the {t},{typ.split()[0].split('(')[0]},")
    return "\r\n".join(lines) + "\r\n"


def build() -> dict[str, bytes]:
    files: dict[str, bytes] = {DUMP: dump_sql().encode("utf-8")}
    files[QUESTIONS] = "".join(
        json.dumps({"question_id": i, "db_id": db, "question": q, "evidence": ev, "SQL": sql, "difficulty": d},
                   ensure_ascii=False) + "\n" for i, (db, d, q, ev, sql) in enumerate(ITEMS)).encode("utf-8")
    dbs: dict[str, list[str]] = {}
    for t, (db, *_rest) in TABLES.items():
        dbs.setdefault(db, []).append(t)
    files[DEV_TABLES] = (json.dumps([{"db_id": db, "table_names_original": ts} for db, ts in dbs.items()],
                                    indent=1) + "\n").encode("utf-8")
    for t, (db, *_rest) in TABLES.items():
        raw = description_csv(t).encode("utf-8")
        files[DESC.format(db=db, t=t)] = (b"\xef\xbb\xbf" + raw) if t == "sale" else raw   # one BOM file
    return files


def lock_for(files: dict[str, bytes], prepared: dict | None) -> dict:
    lock = {"comment": "Synthetic BIRD-shaped fixture for CI (scripts/make_bird_mini.py). Not BIRD data.",
            "sources": {"fixture": {"generator": "scripts/make_bird_mini.py"}},
            "questions": QUESTIONS,
            "files": {rel: {"bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()} for rel, b in sorted(files.items())},
            "import": {"source": DUMP, "removed_owner_to": {"owner": OWNER, "count": len(TABLES)}}}
    if prepared:
        lock["files"][IMPORT_FILE] = {"bytes": prepared["output_bytes"], "sha256": prepared["output_sha256"]}
        lock["import"].update({"removed_owner_to": prepared["removed_owner_to"], "copy_rows": prepared["copy_rows"],
                               "copy_rows_total": prepared["copy_rows_total"]})
    return lock


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    sys.path.insert(0, str(ROOT / "scripts"))
    from prepare_bird_dump import prepare   # the real prepare step: scan, strip OWNER TO, count COPY rows

    files = build()
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / "src.sql", Path(tmp) / "out.sql"
        src.write_bytes(files[DUMP])
        prepared = prepare(src, dst, owner=OWNER, expected_removed=len(TABLES))
    files["data_lock.json"] = (json.dumps(lock_for(files, prepared), indent=1) + "\n").encode("utf-8")
    if args.check:
        bad = [rel for rel, b in files.items() if not (FIX / rel).exists() or (FIX / rel).read_bytes() != b]
        if bad:
            print(f"fixture differs from a fresh build: {bad}", file=sys.stderr)
            return 1
        print(f"fixture up to date ({len(files)} files)")
        return 0
    for rel, b in files.items():
        p = FIX / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b)
    print(f"wrote {len(files)} files under {FIX.relative_to(ROOT)}; {prepared['copy_rows_total']} rows in "
          f"{len(prepared['copy_rows'])} tables")
    return 0


if __name__ == "__main__":
    sys.exit(main())
