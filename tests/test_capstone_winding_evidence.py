"""Synthetic winding paths, ownership ambiguity, and indexed record checks."""

from contextlib import closing
import sqlite3

import pytest

from scripts.capstone_winding_evidence import (
    SITES,
    W,
    X,
    inventory,
    indexed_probe,
    outside_control,
    compare_paths,
    check_edges,
    check_definitions,
)


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
        CREATE TABLE _dg_tables(source_schema,source_table,storage,physical_name);
        CREATE TABLE t_a(ID PRIMARY KEY,CONNECTIVE_PG_ID);
        CREATE TABLE t_b(ID PRIMARY KEY,PG_ID);
        CREATE TABLE t_c(ID PRIMARY KEY,ST_ID);
        CREATE TABLE t_d(ID PRIMARY KEY,ST_ID,TRANSFM_ID);
        INSERT INTO t_a VALUES ('p','root');
        INSERT INTO t_b VALUES ('s','child'),('z','outside');
        INSERT INTO t_c VALUES ('x','s'),('y','z'),('no-child','p');
        INSERT INTO t_d VALUES ('w','p','x'),('ok','s','x'),('control','z','y');
        """)
        tables = [t.split(".")[1] for t, _ in SITES.values()] + [X, W]
        db.executemany(
            "INSERT INTO _dg_tables VALUES ('SG_DATACENTER',?,'data',?)",
            zip(tables, ["t_a", "t_b", "t_c", "t_d"], strict=True),
        )
        yield db


def test_preserve_conflicting_paths_and_verify_control_owner(db):
    owners, x, w = inventory(db, db, {"root", "child"})
    assert owners == {"p": ("plant", "root"), "s": ("substation", "child")}
    assert w == {"w": ("p", "x", "s"), "ok": ("s", "x", "s")}
    assert x.keys() - {v[1] for v in w.values()} == {"no-child"}
    outside_control(db, db, "control", {"root", "child"})
    with pytest.raises(AssertionError):
        outside_control(db, db, "ok", {"root", "child"})


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO t_b VALUES ('p','outside')",
        "INSERT INTO t_b VALUES ('p','root')",
        "UPDATE t_d SET ST_ID='z' WHERE ID='ok'",
        "UPDATE t_d SET TRANSFM_ID='y' WHERE ID='ok'",
        "DELETE FROM t_c WHERE ID='x'",
        "UPDATE t_d SET TRANSFM_ID=NULL WHERE ID='ok'",
    ],
)
def test_reject_missing_ambiguous_or_cross_region_owners(db, sql):
    db.execute(sql)
    with pytest.raises(ValueError):
        inventory(db, db, {"root", "child"})


def test_probe_requires_id_index_and_counts_all_null_rows(db):
    db.executescript(
        "CREATE TABLE samples(ID, V); INSERT INTO samples VALUES('w',NULL),('w',NULL);"
    )
    with pytest.raises(ValueError):
        indexed_probe(db, "samples", ["w", "ok"])
    db.execute("CREATE INDEX by_id ON samples(ID)")
    assert indexed_probe(db, "samples", ["w", "ok"]) == {"w"}


def test_query_cannot_silently_reassign_the_station():
    row = {
        "t.ID": "w",
        "t.ST_ID": "p",
        "t.TRANSFM_ID": "x",
        "parent.ID": "x",
        "parent.ST_ID": "s",
    }
    expected = {"w": ("p", "x", "s")}
    compare_paths([row], expected)
    for invalid in (
        [],
        [row, row],
        [{**row, "parent.ST_ID": "p"}],
        [{**row, "parent.ID": "y"}],
    ):
        with pytest.raises(ValueError):
            compare_paths(invalid, expected)


def test_matching_id_does_not_override_wrong_station_type():
    ref = dict(object_type="winding", object_id="w")
    station = dict(object_type="plant", object_id="p")
    edge = dict(
        relation="station",
        status="resolved",
        unavailable_target_types=[],
        source_evidence=dict(field="ST_ID", value="p"),
        targets=[dict(object_ref=station)],
    )
    detail = dict(
        object=dict(object_ref=ref),
        relations=[edge],
        gaps=[],
        electrical_topology_verified=False,
    )
    targets = dict(station=("ST_ID", station))
    check_edges(detail, ref, targets)
    edge["targets"] = [dict(object_ref=dict(station, object_type="substation"))]
    with pytest.raises(AssertionError):
        check_edges(detail, ref, targets)


def test_definition_does_not_prove_window_coverage():
    ref = dict(object_type="winding", object_id="w")
    metric = dict(
        measurement_id="k",
        measurement_object_type="1312",
        window_data_verified=False,
        source_evidence=dict(key=dict(OBJ_ID="1312", MEAS_ID="k")),
        name="load",
        unit="MW",
        obsolete=False,
        gaps=[],
        bus_binding_verified=False,
    )
    page = dict(object=dict(object_ref=ref), metrics=[metric], next_offset=None)
    expected = {"k": ("load", "MW", False)}
    check_definitions(page, ref, expected, True)
    for bad in (
        dict(window_data_verified=True),
        dict(measurement_object_type="1311"),
        dict(unit="kW"),
    ):
        with pytest.raises((AssertionError, ValueError)):
            check_definitions(
                dict(page, metrics=[dict(metric, **bad)]), ref, expected, True
            )
