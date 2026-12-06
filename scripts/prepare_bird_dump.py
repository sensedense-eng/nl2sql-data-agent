"""Make the import copy of BIRD_dev.sql: the same file minus its `ALTER ... OWNER TO <author>` lines.

Usage:  python scripts/prepare_bird_dump.py            (check the lock, write data/bird/import/...)
        python scripts/prepare_bird_dump.py --record   (also record the copy's sha256 in the lock;
                                                        done once when the lock is created)

Why: the dump assigns all 99 objects to the author's local role `xiaolongli`. That role does not
exist here and must not be created; under psql ON_ERROR_STOP the first OWNER TO would abort the
import. Without those lines the objects belong to the importing account, bird_owner (decision S2-1).

Checks (any failure exits non-zero and leaves no output file):
1. the source matches eval/bird/data_lock.json (size + sha256);
2. scan_dump finds nothing dangerous in the source, and every OWNER TO names `xiaolongli`;
3. exactly the expected number of lines (99) is removed, only outside COPY data;
4. the copy is scanned again: no OWNER TO left, nothing dangerous, and every other count and every
   table's COPY row count equals the source's.
Nothing in the dump is executed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from scan_dump import OWNER_RE, iter_lines, scan

from data_agent.bird.lock import BIRD_DIR, LOCK_PATH, load_lock, sha256_file, verify

SOURCE = "minidev_2024/MINIDEV_postgresql/BIRD_dev.sql"
OUTPUT = "import/BIRD_dev.noowner.sql"
REPORT = "import/prepare_report.json"
OWNER = "xiaolongli"
EXPECTED_REMOVED = 99


class PrepareError(RuntimeError):
    pass


def prepare(src: Path, dst: Path, *, owner: str = OWNER, expected_removed: int = EXPECTED_REMOVED) -> dict:
    before = scan(src)
    if not before.ok:
        raise PrepareError(f"source has dangerous content: { {k: len(v) for k, v in before.dangerous.items()} }")
    if dict(before.owners) != {owner: expected_removed}:
        raise PrepareError(f"expected {expected_removed} OWNER TO {owner}, found {dict(before.owners)}")

    tmp = dst.with_suffix(dst.suffix + ".tmp")
    dst.parent.mkdir(parents=True, exist_ok=True)
    removed: list[int] = []
    try:
        with open(tmp, "wb") as out:
            for line in iter_lines(src):
                m = None if line.in_data else OWNER_RE.match(line.text)
                if m and m.group(2).strip('"') == owner:
                    removed.append(line.no)
                    continue
                out.write(line.raw)
        if len(removed) != expected_removed:
            raise PrepareError(f"removed {len(removed)} lines, expected {expected_removed}")
        after = scan(tmp)
        if not after.ok:
            raise PrepareError(f"copy has dangerous content: {list(after.dangerous)}")
        if after.counts.get("owner_to", 0) != 0:
            raise PrepareError("OWNER TO lines left in the copy")
        expected_counts = {k: v for k, v in before.counts.items() if k != "owner_to"}
        if dict(after.counts) != expected_counts:
            raise PrepareError(f"statement counts changed: {dict(after.counts)} vs {expected_counts}")
        if after.copy_rows != before.copy_rows or after.lines != before.lines - expected_removed:
            raise PrepareError("COPY data or line count changed")
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            tmp.unlink()
    return {
        "source_sha256": sha256_file(src),
        "output_sha256": sha256_file(dst),
        "output_bytes": dst.stat().st_size,
        "removed_owner_to": {"owner": owner, "count": len(removed), "first_line": removed[0],
                             "last_line": removed[-1]},
        "statement_counts": expected_counts,
        "copy_rows": after.copy_rows,
        "copy_rows_total": sum(after.copy_rows.values()),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--record", action="store_true", help="record the copy's sha256 and row counts in the lock")
    args = ap.parse_args()
    lock = load_lock()
    imp = lock.get("import", {})
    source = imp.get("source", SOURCE)                    # the CI fixture names its own dump (T12)
    owner = imp.get("removed_owner_to", {}).get("owner", OWNER)
    expected = imp.get("removed_owner_to", {}).get("count", EXPECTED_REMOVED)
    src = verify(source, lock=lock)
    dst = BIRD_DIR / OUTPUT
    report = prepare(src, dst, owner=owner, expected_removed=expected)
    (BIRD_DIR / REPORT).write_text(json.dumps(report, indent=1), encoding="utf-8")
    entry = lock["files"].get(OUTPUT)
    if args.record:
        lock["files"][OUTPUT] = {"bytes": report["output_bytes"], "sha256": report["output_sha256"]}
        lock["import"] = {**({"source": source} if source != SOURCE else {}),
                          "removed_owner_to": report["removed_owner_to"], "copy_rows": report["copy_rows"],
                          "copy_rows_total": report["copy_rows_total"]}
        LOCK_PATH.write_text(json.dumps(lock, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"recorded {OUTPUT} in {LOCK_PATH.name}")
    elif entry is None or entry["sha256"] != report["output_sha256"]:
        print(f"FAILED: {OUTPUT} sha256 {report['output_sha256']} does not match the lock", file=sys.stderr)
        dst.unlink()
        return 1
    print(f"wrote {dst} ({report['output_bytes']} bytes, sha256 {report['output_sha256']}); "
          f"removed {report['removed_owner_to']['count']} OWNER TO lines; "
          f"{len(report['copy_rows'])} tables, {report['copy_rows_total']} COPY rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
