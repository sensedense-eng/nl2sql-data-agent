"""Static scan of an untrusted plain-SQL pg_dump file. Reads only; never executes anything.

Usage:  python scripts/scan_dump.py data/bird/minidev_2024/MINIDEV_postgresql/BIRD_dev.sql [--json]
Exit 0 if no dangerous finding, 1 otherwise.

How it reads the file (mirrors psql):
- After a line `COPY ... FROM stdin;` every line is table data until a line that is exactly `\\.`.
  Data lines are never interpreted as SQL, so text inside them is not reported.
- Every other line is either a statement start (column 0) or a continuation (indented or ')').

What counts as dangerous (decision S2-1, bird_notes.md section 3.1):
- psql meta-commands (any line starting with a backslash outside COPY data: \\! \\i \\copy \\connect ...);
- any COPY that is not the pg_dump form `COPY <table> (<cols>) FROM stdin;` (PROGRAM, files, TO);
- CREATE/ALTER/DROP ROLE|USER|GROUP, ALTER SYSTEM, CREATE EXTENSION, CREATE FUNCTION|PROCEDURE,
  CREATE LANGUAGE, triggers/rules/event triggers, GRANT, REVOKE, SET ROLE, SET SESSION AUTHORIZATION,
  DO blocks, CREATE/ALTER/DROP DATABASE, foreign servers, LOAD, any DROP;
- SECURITY DEFINER, server-side file/program functions, search_path anywhere except pg_dump's header;
- SET lines other than pg_dump's standard header settings;
- a statement start this scanner does not recognise, or a second statement after ';' on one line;
- end of file while still inside COPY data.
`ALTER TABLE ... OWNER TO <role>` is not dangerous but is reported (prepare_bird_dump.py removes it).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

COPY_STDIN_RE = re.compile(r'^COPY\s+[\w."]+\s+\([^;]*\)\s+FROM\s+stdin;$', re.I)
COPY_START_RE = re.compile(r"^\s*copy\b", re.I)
OWNER_RE = re.compile(r'^ALTER\s+(TABLE|SEQUENCE|VIEW)\s+[\w."]+\s+OWNER\s+TO\s+("?[\w]+"?);$', re.I)

# pg_dump's standard header: these exact lines are allowed.
HEADER_SET_LINES = {
    "SET statement_timeout = 0;",
    "SET lock_timeout = 0;",
    "SET idle_in_transaction_session_timeout = 0;",
    "SET client_encoding = 'UTF8';",
    "SET standard_conforming_strings = on;",
    "SET check_function_bodies = false;",
    "SET xmloption = content;",
    "SET client_min_messages = warning;",
    "SET row_security = off;",
    "SET default_tablespace = '';",
    "SET default_table_access_method = heap;",
}
HEADER_SEARCH_PATH = "SELECT pg_catalog.set_config('search_path', '', false);"

# Statement starts (column 0), checked in order; the first match decides.
DANGEROUS_STARTS = [
    ("role", r"(create|alter|drop)\s+(role|user|group)\b"),
    ("alter_system", r"alter\s+system\b"),
    ("extension", r"(create|alter|drop)\s+extension\b"),
    ("function", r"(create|alter)\s+(or\s+replace\s+)?(function|procedure|aggregate)\b"),
    ("language", r"create\s+(or\s+replace\s+)?(trusted\s+)?(procedural\s+)?language\b"),
    ("trigger_rule", r"create\s+(or\s+replace\s+)?((constraint\s+)?trigger|rule|event\s+trigger)\b"),
    ("grant", r"grant\b"),
    ("revoke", r"revoke\b"),
    ("set_role", r"(set|reset)\s+(session\s+|local\s+)?(role|session\s+authorization)\b"),
    ("do_block", r"do\b"),
    ("database", r"(create|alter|drop)\s+database\b"),
    ("foreign", r"(create|alter)\s+(server|foreign|user\s+mapping)\b"),
    ("load", r"load\b"),
    ("drop", r"drop\b"),
    ("call", r"call\b"),
]
ALLOWED_STARTS = [
    ("create_table", r"create\s+table\s+[\w.\"]+\s*\($"),
    ("create_sequence", r"create\s+sequence\s+[\w.\"]+$"),
    ("create_index", r"create\s+(unique\s+)?index\s+[\w\"]+\s+on\s+"),
    ("alter_table", r"alter\s+table\s+(only\s+)?[\w.\"]+"),
    ("alter_sequence", r"alter\s+sequence\s+[\w.\"]+\s+owned\s+by\s+"),
    ("setval", r"select\s+pg_catalog\.setval\('[\w.\"]+',\s*\d+,\s*(true|false)\);$"),
]
DANGEROUS_ANYWHERE = [
    ("security_definer", r"security\s+definer"),
    ("program", r"\bprogram\s+'"),
    ("server_side_io", r"\b(pg_read_file|pg_read_binary_file|pg_ls_dir|pg_stat_file|lo_import|lo_export|"
                       r"dblink\w*|pg_execute_server_program|pg_write_server_files|pg_read_server_files)\b"),
]
_dangerous_starts = [(n, re.compile(r"^" + p, re.I)) for n, p in DANGEROUS_STARTS]
_allowed_starts = [(n, re.compile(r"^" + p, re.I)) for n, p in ALLOWED_STARTS]
_dangerous_anywhere = [(n, re.compile(p, re.I)) for n, p in DANGEROUS_ANYWHERE]
_search_path = re.compile(r"search_path", re.I)
_second_stmt = re.compile(r";\s*[^\s-]")  # text after ';' on the same line (not a trailing comment)


@dataclass
class Line:
    no: int
    text: str            # without the line ending
    raw: bytes           # exactly as read, line ending included
    in_data: bool        # a COPY data line or the terminating '\.'
    copy_table: str | None = None


def iter_lines(path: Path) -> Iterator[Line]:
    """Yield every line with psql's COPY-data state. Data lines are tagged and never parsed."""
    in_data, table = False, None
    with open(path, "rb") as fh:
        for no, raw in enumerate(fh, 1):
            text = raw.decode("utf-8", "replace").rstrip("\r\n")
            if in_data:
                yield Line(no, text, raw, True, table)
                if text == "\\.":
                    in_data, table = False, None
                continue
            line = Line(no, text, raw, False)
            if COPY_STDIN_RE.match(text):
                in_data, table = True, text.split()[1]
            yield line


@dataclass
class Report:
    lines: int = 0
    data_lines: int = 0
    non_utf8_lines: int = 0
    eof_in_data: bool = False
    dangerous: dict[str, list[tuple[int, str]]] = field(default_factory=lambda: defaultdict(list))
    counts: Counter = field(default_factory=Counter)
    owners: Counter = field(default_factory=Counter)
    copy_rows: dict[str, int] = field(default_factory=dict)  # table -> data rows (excluding '\.')

    @property
    def ok(self) -> bool:
        return not self.dangerous

    def to_dict(self) -> dict:
        return {"lines": self.lines, "data_lines": self.data_lines, "non_utf8_lines": self.non_utf8_lines,
                "eof_in_data": self.eof_in_data, "ok": self.ok,
                "dangerous": {k: [list(x) for x in v[:20]] for k, v in self.dangerous.items()},
                "dangerous_counts": {k: len(v) for k, v in self.dangerous.items()},
                "counts": dict(self.counts), "owners": dict(self.owners), "copy_rows": self.copy_rows}


def _flag(rep: Report, cat: str, line: Line) -> None:
    rep.dangerous[cat].append((line.no, line.text[:200]))


def classify(line: Line, rep: Report) -> None:
    """Classify one non-data line into rep (counts, owners or dangerous)."""
    s = line.text
    stripped = s.strip()
    if not stripped or stripped.startswith("--"):
        return
    for name, rx in _dangerous_anywhere:
        if rx.search(s):
            _flag(rep, name, line)
    if _search_path.search(s) and s != HEADER_SEARCH_PATH:
        _flag(rep, "search_path", line)
    if stripped.startswith("\\"):
        _flag(rep, "psql_meta", line)
        return
    if s[0] in " \t)":  # continuation of a multi-line statement
        rep.counts["continuation"] += 1
        return
    if _second_stmt.search(s.split("--", 1)[0]) and not s.startswith("COPY "):
        _flag(rep, "two_statements_on_line", line)
    if COPY_START_RE.match(s):
        if COPY_STDIN_RE.match(s):
            rep.counts["copy_stdin"] += 1
        else:
            _flag(rep, "copy_other", line)
        return
    if s.upper().startswith(("SET ", "RESET ")):
        if dict(_dangerous_starts)["set_role"].match(s):
            _flag(rep, "set_role", line)
        elif s in HEADER_SET_LINES:
            rep.counts["set_header"] += 1
        else:
            _flag(rep, "set_other", line)
        return
    if s == HEADER_SEARCH_PATH:
        rep.counts["set_config_search_path_header"] += 1
        return
    m = OWNER_RE.match(s)
    if m:
        rep.counts["owner_to"] += 1
        rep.owners[m.group(2).strip('"')] += 1
        return
    for name, rx in _dangerous_starts:
        if rx.match(s):
            _flag(rep, name, line)
            return
    for name, rx in _allowed_starts:
        if rx.match(s):
            rep.counts[name] += 1
            return
    _flag(rep, "unrecognized", line)


def scan(path: Path) -> Report:
    rep = Report()
    last: Line | None = None
    for line in iter_lines(path):
        rep.lines += 1
        try:
            line.raw.decode("utf-8")
        except UnicodeDecodeError:
            rep.non_utf8_lines += 1
        last = line
        if line.in_data:
            if line.text != "\\.":
                rep.data_lines += 1
                rep.copy_rows[line.copy_table] = rep.copy_rows.get(line.copy_table, 0) + 1
            continue
        if COPY_STDIN_RE.match(line.text):
            rep.copy_rows.setdefault(line.text.split()[1], 0)
        classify(line, rep)
    if last is not None and last.in_data and last.text != "\\.":
        rep.eof_in_data = True
        rep.dangerous["eof_in_copy_data"].append((last.no, "file ends inside COPY data"))
    rep.dangerous = dict(rep.dangerous)
    return rep


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("path", type=Path)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    rep = scan(args.path)
    if args.json:
        print(json.dumps(rep.to_dict(), ensure_ascii=False, indent=1))
    else:
        print(f"lines {rep.lines}, COPY data lines {rep.data_lines}, non-UTF-8 lines {rep.non_utf8_lines}")
        print("counts:", dict(rep.counts))
        print("OWNER TO:", dict(rep.owners) or "none")
        if rep.ok:
            print("dangerous: none")
        for cat, hits in rep.dangerous.items():
            print(f"DANGEROUS {cat}: {len(hits)}")
            for no, text in hits[:5]:
                print(f"  L{no}: {text}")
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
