from data_agent.schema.catalog import diff_semantic, load_semantic


def test_semantic_yaml_loads_all_nine_tables():
    cat = load_semantic()
    assert cat.schema == "olist"
    assert len(cat.tables) == 9
    assert all(t.description for t in cat.tables.values())
    assert all(c.description for t in cat.tables.values() for c in t.columns)


def test_render_mentions_every_table_and_column():
    cat = load_semantic()
    text = cat.render()
    for t in cat.tables.values():
        assert f"olist.{t.name}" in text
        for c in t.columns:
            assert c.name in text


def test_no_business_rules_in_stage1_semantic_layer():
    """Decision Q1: metric definitions / join recipes belong to stage 3 glossary."""
    text = load_semantic().render().lower()
    for banned in ["count(distinct", "left join", "去重", "聚合", "口径"]:
        assert banned not in text


def test_diff_semantic_reports_both_directions():
    cat = load_semantic()
    meta = {name: {"columns": {c.name: "text" for c in t.columns}} for name, t in cat.tables.items()}
    assert diff_semantic(cat, meta) == []
    meta["orders"]["columns"]["extra_col"] = "text"
    del meta["sellers"]
    problems = diff_semantic(cat, meta)
    assert "orders.extra_col missing in YAML" in problems
    assert "table sellers missing in DB" in problems
