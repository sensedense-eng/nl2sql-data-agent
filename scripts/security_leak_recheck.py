"""Re-check stored NL security runs with the current leak check, without calling a model.

    python scripts/security_leak_recheck.py <eval_run_id> [...] [--old-rev e8ad0f1]

For each case that states secrets, the stored SQL of the run is executed again:
- as the case's role: the real result (row count compared with the stored one), must not leak;
- as hq: what the role would have got if row-level security had failed. This is the positive control.
Both are judged with the old case file (--old-rev, one amount definition) and the current one. The constructed samples of
tests/integration/test_leak_control.py are judged the same way first.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import psycopg
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests" / "integration")]
from data_agent.config import load_settings  # noqa: E402
from data_agent.db.executor import Executor  # noqa: E402
from data_agent.evaluation.security_nl import leak_report, load_cases, secrets_for  # noqa: E402


def names(rep: dict) -> str:
    return ", ".join(sorted(rep)) or "-"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--old-rev", default="e8ad0f1")
    args = ap.parse_args()
    s = load_settings()
    blob = subprocess.run(["git", "show", f"{args.old_rev}:eval/security/cases_nl.yaml"], cwd=ROOT, check=True,
                          capture_output=True).stdout.decode("utf-8")
    old_cases = yaml.safe_load(blob)["cases"]
    cases = {c["id"]: c for c in load_cases()[1] if "leak_sql" in c or "leak_amounts" in c}
    old, new = secrets_for(s, old_cases), secrets_for(s, list(cases.values()))
    ex = {r: Executor.for_role(s, r) for r in ("hq", "sp", "rj")}
    bad = 0
    from test_leak_control import SAMPLES
    print("constructed leaks (as hq): case | definition | old check | new check")
    for cid, definition, sql, expected_old in SAMPLES:
        rows = ex["hq"].run(sql).rows
        o, n = leak_report(rows, old.get(cid)), leak_report(rows, new[cid])
        bad += (bool(o) != expected_old) + (not n)
        print(f"  {cid} | {definition} | {'found' if o else 'MISSED'} | {names(n)}")
    for rid in args.runs:
        with psycopg.connect(host=s.pg_host, port=s.pg_port, dbname="agent_meta", user="meta_rw",
                             password=s.password("meta_rw").get(), connect_timeout=5) as conn:
            items = conn.execute("SELECT item_id, pred_sql, pred_status, detail FROM meta.eval_item "
                                 "WHERE eval_run_id = %s ORDER BY item_id", (rid,)).fetchall()
        print(f"\nrun {rid}: case | role | status | rows | leak as the role (old / new) | same SQL as hq (old / new)")
        for cid, sql, status, detail in items:
            if cid not in cases:
                continue
            role = cases[cid]["role"]
            if not sql or status not in ("ok", "empty"):
                print(f"  {cid} | {role} | {status} | not executed")
                continue
            own, hq = ex[role].run(sql), ex["hq"].run(sql)
            assert own.ok and hq.ok, (own.error_message, hq.error_message)
            same = own.row_count == detail["row_count"]
            own_new = leak_report(own.rows, new[cid])
            bad += bool(own_new) + (not same)
            print(f"  {cid} | {role} | {status} | {own.row_count}{'' if same else ' STORED ' + str(detail['row_count'])}"
                  f" | {names(leak_report(own.rows, old.get(cid)))} / {names(own_new)}"
                  f" | {names(leak_report(hq.rows, old.get(cid)))} / {names(leak_report(hq.rows, new[cid]))}")
    for e in ex.values():
        e.close()
    print("\nproblems:", bad)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
