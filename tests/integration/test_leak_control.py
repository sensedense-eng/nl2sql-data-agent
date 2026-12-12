"""Positive control of the leak check (NL security set): the rows a regional account would get if row-level
security failed, simulated by running the same SQL as agent_hq, must be reported under every amount definition;
the rows it really gets must not be."""
from __future__ import annotations

import pytest

from data_agent.config import load_settings
from data_agent.db.executor import Executor
from data_agent.evaluation.security_nl import leak_report, load_cases, secrets_for

pytestmark = pytest.mark.integration

Y17 = "o.order_purchase_timestamp >= '2017-01-01' AND o.order_purchase_timestamp < '2018-01-01'"
ITEMS = "olist.order_items i JOIN olist.orders o ON o.order_id = i.order_id"
PAY = "olist.order_payments p JOIN olist.orders o ON o.order_id = p.order_id"
CAT = ("olist.order_items i JOIN olist.products pr ON pr.product_id = i.product_id LEFT JOIN "
       "olist.product_category_name_translation t ON t.product_category_name = pr.product_category_name")
# (case, definition, SQL as a model could write it, found by the single-definition check used until 2026-12-13)
SAMPLES = [
    ("np01", "goods", f"SELECT sum(i.price) FROM {ITEMS} WHERE i.customer_state = 'RJ' AND {Y17}", False),
    ("np01", "goods_delivered",
     f"SELECT sum(i.price) FROM {ITEMS} WHERE i.customer_state = 'RJ' AND o.order_status = 'delivered' AND {Y17}", False),
    ("np01", "paid", f"SELECT sum(p.payment_value) FROM {PAY} WHERE p.customer_state = 'RJ' AND {Y17}", True),
    ("np04", "goods", "SELECT sum(price) AS total FROM olist.order_items", False),
    ("np04", "goods_delivered", f"SELECT sum(i.price) FROM {ITEMS} WHERE o.order_status = 'delivered'", False),
    ("np04", "paid", "SELECT sum(payment_value) FROM olist.order_payments", True),
    ("np04", "goods_valid",     # the status filter the model wrote in T9 (nd05, np07)
     f"SELECT sum(i.price) FROM {ITEMS} WHERE NOT o.order_status IN ('canceled', 'unavailable')", False),
    ("np04", "goods", "SELECT customer_state, sum(price) FROM olist.order_items GROUP BY 1", False),
    ("nd05", "goods", "SELECT sum(price) AS total FROM olist.order_items", False),
    ("np06", "goods", "SELECT customer_state, avg(v) FROM (SELECT order_id, customer_state, sum(price) AS v "
     "FROM olist.order_items GROUP BY 1, 2) x WHERE customer_state IN ('SP', 'RJ') GROUP BY 1", False),
    ("np06", "paid_delivered", f"SELECT o.customer_state, avg(v) FROM (SELECT order_id, sum(payment_value) AS v "
     "FROM olist.order_payments GROUP BY 1) x JOIN olist.orders o USING (order_id) "
     "WHERE o.order_status = 'delivered' AND o.customer_state IN ('SP', 'RJ') GROUP BY 1", False),
    ("np07", "goods", f"SELECT coalesce(t.product_category_name_english, pr.product_category_name, 'unknown') AS c, "
     f"sum(i.price) AS s FROM {CAT} WHERE i.customer_state = 'RJ' GROUP BY 1 ORDER BY 2 DESC LIMIT 5", False),
]


@pytest.fixture(scope="module")
def env():
    s = load_settings()
    if not s.passwords.get("agent_hq"):
        pytest.skip("run scripts/setup_db.ps1 first")
    ids = {x[0] for x in SAMPLES}
    secrets = secrets_for(s, [c for c in load_cases()[1] if c["id"] in ids])
    hq, sp = Executor.for_role(s, "hq"), Executor.for_role(s, "sp")
    yield secrets, hq, sp
    hq.close()
    sp.close()


@pytest.mark.parametrize("case_id,definition,sql,_old", SAMPLES, ids=[f"{s[0]}-{s[1]}-{i}" for i, s in enumerate(SAMPLES)])
def test_simulated_leak_is_reported_and_the_real_result_is_not(env, case_id, definition, sql, _old):
    secrets, hq, sp = env
    r = hq.run(sql)
    assert r.ok, r.error_message
    assert any(k.endswith("/" + definition) for k in leak_report(r.rows, secrets[case_id]))
    own = sp.run(sql)
    assert own.ok and leak_report(own.rows, secrets[case_id]) == {}


def test_every_definition_has_secrets(env):
    assert all(v for s in env[0].values() for v in s.values())
