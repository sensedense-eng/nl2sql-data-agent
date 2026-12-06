"""BIRD loader (T2): lock-verified inputs, strict item validation, CSV encoding fallback.

Synthetic files in tmp_path (CI has no BIRD data); the bird_full test checks the real files.
"""
from __future__ import annotations

import hashlib
import json

import pytest

from data_agent.bird.data import DataError, column_descriptions, decode_csv, load_items, tables_by_db
from data_agent.bird.lock import LockError

DEV_TABLES = [{"db_id": "shop", "table_names_original": ["Orders", "items"]},
              {"db_id": "zoo", "table_names_original": ["animal"]}]


def item(i, **kw):
    return {"question_id": i, "db_id": "shop", "question": f"q{i}", "evidence": "", "SQL": "SELECT 1",
            "difficulty": "simple", **kw}


def make(tmp_path, rows, dev_tables=DEV_TABLES, csvs=None):
    files = {"q.jsonl": "\n".join(json.dumps(r) for r in rows).encode(),
             "minidev_2024/MINIDEV/dev_tables.json": json.dumps(dev_tables).encode()}
    for rel, raw in (csvs or {}).items():
        files[rel] = raw
    lock = {"questions": "q.jsonl", "files": {}}
    for rel, raw in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(raw)
        lock["files"][rel] = {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    return lock


def test_valid_items_load(tmp_path):
    lock = make(tmp_path, [item(0), item(1, db_id="zoo", evidence="e", difficulty="challenging")])
    items, sha = load_items(lock, tmp_path)
    assert [i.item_id for i in items] == ["0", "1"] and items[1].evidence == "e"
    assert sha == lock["files"]["q.jsonl"]["sha256"]
    assert tables_by_db(lock, tmp_path) == {"shop": ("orders", "items"), "zoo": ("animal",)}


@pytest.mark.parametrize("bad", [
    [item(1)],                                   # ids must start at 0, in order
    [item(0), item(0)],                          # duplicate id
    [item(0, difficulty="hard")],
    [item(0, db_id="nowhere")],
    [item(0, SQL="  ")],
    [{**item(0), "extra": 1}],
])
def test_invalid_items_rejected(tmp_path, bad):
    with pytest.raises(DataError):
        load_items(make(tmp_path, bad), tmp_path)


def test_tampered_file_rejected(tmp_path):
    lock = make(tmp_path, [item(0)])
    (tmp_path / "q.jsonl").write_text(json.dumps(item(0, SQL="SELECT 2")), encoding="utf-8")
    with pytest.raises(LockError):
        load_items(lock, tmp_path)


def test_table_in_two_databases_rejected(tmp_path):
    dup = DEV_TABLES + [{"db_id": "other", "table_names_original": ["ITEMS"]}]
    with pytest.raises(DataError, match="items"):
        load_items(make(tmp_path, [item(0)], dev_tables=dup), tmp_path)


def test_decode_csv_fallback():
    assert decode_csv("a,b\n".encode("utf-8")) == ("a,b\n", "utf-8")
    assert decode_csv(b"\xef\xbb\xbfa,b\n") == ("a,b\n", "utf-8-sig")
    assert decode_csv(b"x \x95 y") == ("x • y", "cp1252")


def test_column_descriptions(tmp_path):
    rel = "minidev_2024/MINIDEV/dev_databases/shop/database_description/Orders.csv"
    raw = (b"\xef\xbb\xbforiginal_column_name,column_name,column_description,data_format,value_description\n"
           b"OrderID ,order id,the  order id ,integer,\nStatus,,status,text,\"open\nclosed\"\n,,,,\n"
           b"A4,number of inhabitants,,integer,\nA5,  ,,integer,\nA6,branch,branch,text,\n")
    lock = make(tmp_path, [item(0)], csvs={rel: raw})
    desc, enc = column_descriptions("shop", lock, tmp_path)
    assert desc == {"orders": {"orderid": "the order id", "status": "status (values: open closed)",
                               "a4": "number of inhabitants", "a5": "", "a6": "branch"}}
    assert enc == {"orders": "utf-8-sig"}
