"""Schema retrieval (T7) on a synthetic catalog: BM25 ranking, k / min_ratio, bridge and FK-parent rules,
small databases kept whole, and the rendered subset drops foreign keys to tables left out."""
from data_agent.schema.catalog import Catalog, Column, Table
from data_agent.schema.retriever import PARAMS, SchemaRetriever, split_name, terms


def cat():
    t = {
        "races": Table("races", "race events", [Column("raceId"), Column("year"), Column("circuitId")],
                       foreign_keys=[("circuitId", "circuits", "circuitId")]),
        "circuits": Table("circuits", "race tracks", [Column("circuitId"), Column("country")]),
        "drivers": Table("drivers", "racing drivers", [Column("driverId"), Column("surname"),
                                                       Column("nationality")]),
        "results": Table("results", "finishing positions", [Column("raceId"), Column("driverId"),
                                                            Column("position")],
                         foreign_keys=[("raceId", "races", "raceId"), ("driverId", "drivers", "driverId")]),
        "seasons": Table("seasons", "championship seasons", [Column("year"), Column("url")]),
        "status": Table("status", "status codes", [Column("statusId"), Column("status")]),
    }
    return Catalog(schema="bird", tables=t)


def test_split_and_terms():
    assert split_name("driverStandingsId") == "driver Standings Id"
    assert "driver" in terms("driverId of the race") and "the" not in terms("driverId of the race")


def test_ranking_picks_named_tables_and_parents():
    r = SchemaRetriever(cat())
    sel = r.select("Which driver nationality has the most finishing positions?")
    assert "drivers" in sel.tables and "results" in sel.tables
    assert not sel.full


def test_parents_rule_adds_referenced_tables():
    base = {**PARAMS, "k": 1, "min_ratio": 0.0, "bridge": False}
    on = SchemaRetriever(cat(), {**base, "parents": True}).select("finishing positions")
    off = SchemaRetriever(cat(), {**base, "parents": False}).select("finishing positions")
    assert off.tables == ["results"]
    assert set(on.tables) == {"results", "races", "drivers"} and set(on.bridged) == {"races", "drivers"}


def test_bridge_rule_adds_join_table():
    p = {**PARAMS, "k": 2, "min_ratio": 0.0, "parents": False, "bridge": True}
    sel = SchemaRetriever(cat(), p).select("race events and racing drivers surname")
    assert {"races", "drivers"} <= set(sel.tables) and "results" in sel.bridged


def test_min_ratio_and_k_cap():
    p = {**PARAMS, "k": 2, "min_ratio": 0.0, "parents": False, "bridge": False}
    assert len(SchemaRetriever(cat(), p).select("race drivers circuits seasons status").tables) == 2


def test_no_match_or_small_database_keeps_everything():
    r = SchemaRetriever(cat())
    sel = r.select("zzz qqq")
    assert sel.full and sel.reason == "no table matched" and len(sel.tables) == 6
    small = Catalog(schema="bird", tables={k: v for k, v in cat().tables.items() if k in ("races", "circuits")})
    assert SchemaRetriever(small).select("race").reason == "small database"


def test_subset_render_drops_dangling_foreign_keys():
    r = SchemaRetriever(cat())
    sub = r.subset(["results", "drivers"])
    assert set(sub.tables) == {"results", "drivers"}
    assert sub.tables["results"].foreign_keys == [("driverId", "drivers", "driverId")]
    assert len(cat().tables["results"].foreign_keys) == 2   # the original catalog is untouched
    text, sel = r.schema_text("zzz")
    assert sel.full and text == cat().render()
