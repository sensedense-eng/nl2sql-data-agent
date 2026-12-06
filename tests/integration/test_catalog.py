import pytest

from conftest import connect
from data_agent.schema.catalog import build_catalog

pytestmark = pytest.mark.integration


def test_semantic_layer_matches_database_and_gets_keys():
    with connect("agent_hq") as conn:
        cat = build_catalog(conn)  # raises if YAML and DB disagree
    assert cat.tables["order_reviews"].primary_key == ["review_id", "order_id"]
    assert ("customer_id", "customers", "customer_id") in cat.tables["orders"].foreign_keys
    assert cat.tables["order_items"].columns[0].data_type == "text"
    text = cat.render()
    assert "主键：(order_id, order_item_id)" in text
