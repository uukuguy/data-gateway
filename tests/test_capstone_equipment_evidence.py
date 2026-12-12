"""Ambiguity, coverage and cardinality checks on synthetic relationships."""

import sqlite3
from contextlib import closing

import pytest

from scripts.capstone_equipment_evidence import (
    SITES,
    UNIT,
    ownership,
    reference,
    request,
)


def row(**changes):
    return {
        "t.ID": "unit",
        "t.ST_ID": "site",
        "plant.ID": "site",
        "plant.CONNECTIVE_PG_ID": "grid",
        "substation.ID": None,
        "substation.PG_ID": None,
        **changes,
    }


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [row(), row()],
        [row(**{"t.ID": "other"})],
        [row(**{"t.ST_ID": None})],
        [row(**{"plant.ID": "wrong"})],
        [row(**{"plant.ID": None, "plant.CONNECTIVE_PG_ID": None})],
        [row(**{"substation.ID": "site", "substation.PG_ID": "grid"})],
        [row(**{"plant.CONNECTIVE_PG_ID": None})],
        [row(**{"plant.CONNECTIVE_PG_ID": "outside"})],
        [row(**{"substation.PG_ID": "grid"})],
    ],
)
def test_does_not_infer_unique_ownership(rows):
    with pytest.raises(ValueError):
        ownership(rows, ["unit"], {"grid"})


def test_left_joins_preserve_missing_or_ambiguous_station():
    query = request(["unit"])
    assert query["filters"] == [{"field": "t.ID", "op": "in", "value": ["unit"]}]
    assert [(j["kind"], j["table"]) for j in query["joins"]] == [
        ("left", table) for table, _ in SITES.values()
    ]
    assert ownership([row()], ["unit"], {"grid"}) == {"unit": ("plant", "site", "grid")}
    other = row(
        **{
            "plant.ID": None,
            "plant.CONNECTIVE_PG_ID": None,
            "substation.ID": "site",
            "substation.PG_ID": "grid",
        }
    )
    assert ownership([other], ["unit"], {"grid"}) == {
        "unit": ("substation", "site", "grid")
    }


def test_source_lookup_detects_collision_even_outside_selected_grids():
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
        CREATE TABLE _dg_tables(source_schema,source_table,storage,physical_name);
        CREATE TABLE t_1(ID,ST_ID);
        CREATE TABLE t_2(ID,CONNECTIVE_PG_ID);
        CREATE TABLE t_3(ID,PG_ID);
        INSERT INTO t_1 VALUES ('unit','site');
        """)
        for idx, name in enumerate([UNIT, *(table for table, _ in SITES.values())], 1):
            db.execute(
                "INSERT INTO _dg_tables VALUES (?,?,'data',?)",
                (*name.split("."), f"t_{idx}"),
            )
        with pytest.raises(ValueError, match="unresolved"):
            reference(db, db, {"unit"})
        db.execute("INSERT INTO t_2 VALUES ('site','grid')")
        assert reference(db, db, {"unit"}) == {"unit": ("plant", "site", "grid")}
        db.execute("INSERT INTO t_3 VALUES ('site','outside')")
        with pytest.raises(ValueError, match="multiple"):
            reference(db, db, {"unit"})


@pytest.mark.parametrize(
    "plan",
    [
        None,
        {"uses_index": True, "full_scan": True, "scan_aliases": ["plant"]},
        {"uses_index": False, "full_scan": False, "scan_aliases": []},
        {"uses_index": True, "full_scan": False, "scan_aliases": ["t"]},
    ],
)
def test_no_execution_without_index_evidence(plan):
    import asyncio
    from scripts.capstone_region_evidence import execute

    async def call(provider, native, **kwargs):
        assert native == "prepare_data_query"
        return dict(
            query_executed=False,
            execution_allowed=True,
            query_ref="plan",
            scan_risk="unknown",
            limit=1,
            execution_plan=dict(kind="sqlite_explain_query_plan", **plan)
            if plan
            else None,
        )

    with pytest.raises(ValueError, match="indexed plan"):
        asyncio.run(execute(call, request(["unit"]), require_index=True))
