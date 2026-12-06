"""Golden items name their role; role items (题面 只看我有权限看到的订单) are asked and scored as a regional account."""
from __future__ import annotations

import copy

import pytest
import yaml

from data_agent.evaluation import golden
from data_agent.evaluation.golden import load_items, validate_items

ROLE_ITEMS = {"g11_sp_orders_by_quarter_2018": "agent_sp", "g12_rj_top10_cities": "agent_rj",
              "g13_sp_avg_order_value_delivered": "agent_sp"}


def signed():
    return {it["id"]: it for it in load_items()[0]}


def test_role_items_carry_their_regional_role():
    items = signed()
    assert {i: items[i]["role"] for i in ROLE_ITEMS} == ROLE_ITEMS
    marked = {i for i, it in items.items() if golden.ROLE_ITEM_MARKER in it["question"]}
    assert marked == set(ROLE_ITEMS)


@pytest.mark.parametrize("iid", sorted(ROLE_ITEMS))
@pytest.mark.parametrize("bad", [None, "", "<absent>"])
def test_role_item_without_role_is_an_error(iid, bad):
    it = copy.deepcopy(signed()[iid])
    if bad == "<absent>":
        del it["role"]
    else:
        it["role"] = bad
    with pytest.raises(ValueError, match=f"{iid}: missing 'role'"):
        validate_items([it])


def test_role_item_as_hq_is_an_error():
    it = copy.deepcopy(signed()["g11_sp_orders_by_quarter_2018"])
    it["role"] = "agent_hq"
    with pytest.raises(ValueError, match="regional"):
        validate_items([it])


@pytest.mark.parametrize("role", ["sp", "agent_nopolicy", "postgres"])
def test_role_must_be_an_app_account(role):
    it = copy.deepcopy(signed()["g01_monthly_orders_2017"])
    it["role"] = role
    with pytest.raises(ValueError, match="not an app account"):
        validate_items([it])


def test_load_items_refuses_a_file_with_a_roleless_item(tmp_path, monkeypatch):
    data = yaml.safe_load(golden.SIGNED_PATH.read_text(encoding="utf-8"))
    for it in data["items"]:
        if it["id"] == "g12_rj_top10_cities":
            del it["role"]
    p = tmp_path / "olist_golden.yaml"
    p.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    monkeypatch.setattr(golden, "SIGNED_PATH", p)
    with pytest.raises(ValueError, match="g12_rj_top10_cities: missing 'role'"):
        load_items()


def test_all_signed():
    items = signed()
    assert len(items) == 20
    assert {(it["reviewed_by"], it["reviewed_on"]) for it in items.values()} == {("sensedense-eng", "2026-12-06")}
