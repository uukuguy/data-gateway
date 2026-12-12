"""Preserve direct relationships while checking both winding station paths."""

from contextlib import closing
import sqlite3

import pytest

from grid_database.database.backend import DatabaseBackend
from grid_database.database.drivers import SQLiteDriver
from grid_database.domain.business import BusinessObjects
from grid_database.toolsets.objects.operations import Operations


@pytest.fixture
def sample(tmp_path, monkeypatch):
    path = tmp_path / "objects.sqlite"
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE SG_CON_SUBSTATION_B(ID TEXT PRIMARY KEY,NAME TEXT);
        CREATE TABLE SG_CON_PLANT_B(ID TEXT PRIMARY KEY,NAME TEXT);
        CREATE TABLE SG_DEV_PWRTRANSFM_B(ID TEXT PRIMARY KEY,NAME TEXT,ST_ID TEXT);
        CREATE TABLE SG_DEV_TRANSFMWD_B(ID TEXT PRIMARY KEY,NAME TEXT,ST_ID TEXT,TRANSFM_ID TEXT);
        INSERT INTO SG_CON_SUBSTATION_B VALUES ('s','same');
        INSERT INTO SG_CON_PLANT_B VALUES ('p','same');
        INSERT INTO SG_DEV_PWRTRANSFM_B VALUES ('x','main','s');
        INSERT INTO SG_DEV_TRANSFMWD_B VALUES ('w','coil','p','x');
        """)
        gateway = Operations()
        gateway.metadata_database = DatabaseBackend(
            SQLiteDriver(path), source_id="fixture", schemas=["main"]
        )
        objects = BusinessObjects(gateway.metadata_database, "main")
        monkeypatch.setattr(
            "grid_database.domain.business.BusinessObjects", lambda backend: objects
        )
        yield gateway, objects, db


def ref(kind="winding", key="w"):
    return dict(source_instance="fixture", object_type=kind, object_id=key)


def test_different_ids_with_same_label_are_not_merged(sample):
    gateway, objects, _ = sample
    direct = objects.get(ref())
    packet = gateway.get_business_object(ref())
    assert packet["status"] == "partial"
    assert [g["reason"] for g in packet["gaps"]] == ["winding_station_conflict"]
    data = packet["data"]
    assert data["relations"] == direct["relations"] and not direct["gaps"]
    check = data["station_check"]
    assert check["status"] == "conflict" and check["auto_selected"] is False
    assert check["winding_station_ref"] == ref("plant", "p")
    assert check["transformer_ref"] == ref("transformer", "x")
    assert check["transformer_station_ref"] == ref("substation", "s")
    assert check["transformer_station_evidence"] == dict(
        table="main.SG_DEV_PWRTRANSFM_B", field="ST_ID", value="s"
    )
    assert not data["electrical_topology_verified"]


def test_consistent_station_does_not_verify_topology(sample):
    gateway, _, db = sample
    db.execute("UPDATE SG_DEV_TRANSFMWD_B SET ST_ID='s'")
    packet = gateway.get_business_object(ref())
    assert packet["status"] == "ok" and not packet["gaps"]
    data = packet["data"]
    assert data["station_check"]["status"] == "consistent"
    assert not data["electrical_topology_verified"]
    assert (
        "station_check"
        not in gateway.get_business_object(ref("transformer", "x"))["data"]
    )


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE SG_DEV_PWRTRANSFM_B SET ST_ID=NULL",
        "UPDATE SG_DEV_PWRTRANSFM_B SET ST_ID='000'",
        "UPDATE SG_DEV_PWRTRANSFM_B SET ST_ID='missing'",
        "INSERT INTO SG_CON_PLANT_B VALUES ('s','duplicate')",
        "INSERT INTO SG_CON_SUBSTATION_B VALUES ('p','duplicate')",
        "UPDATE SG_DEV_TRANSFMWD_B SET ST_ID=NULL",
        "UPDATE SG_DEV_TRANSFMWD_B SET TRANSFM_ID='unknown'",
        "DROP TABLE SG_CON_PLANT_B",
        "ALTER TABLE SG_DEV_PWRTRANSFM_B DROP COLUMN ST_ID",
    ],
)
def test_absence_or_ambiguity_cannot_prove_a_conflict(sample, change):
    gateway, _, db = sample
    db.execute(change)
    packet = gateway.get_business_object(ref())
    assert packet["status"] == "partial"
    reasons = {g["reason"] for g in packet["gaps"]}
    assert (
        "winding_station_unverified" in reasons
        and "winding_station_conflict" not in reasons
    )
    check = packet["data"]["station_check"]
    assert check["status"] == "unverified" and not check["auto_selected"]
    assert (
        check["transformer_station_ref"] is None or check["winding_station_ref"] is None
    )


def test_commit_between_reads_rejects_the_pair(sample, monkeypatch):
    gateway, objects, db = sample
    original = objects.get

    def changed(obj):
        data = original(obj)
        if obj["object_type"] == "winding":
            db.execute("UPDATE SG_DEV_PWRTRANSFM_B SET ST_ID='p'")
        return data

    monkeypatch.setattr(objects, "get", changed)
    packet = gateway.get_business_object(ref())
    assert packet["status"] == "error" and packet["data"] is None
    assert packet["gaps"][0]["reason"] == "source_changed"


def test_parent_gap_is_distinguished_from_missing_transformer(sample):
    gateway, _, db = sample
    db.execute("UPDATE SG_DEV_PWRTRANSFM_B SET ST_ID='missing'")
    check = gateway.get_business_object(ref())["data"]["station_check"]
    assert check["transformer_station_status"] == "unresolved"
    assert check["transformer_station_evidence"]["value"] == "missing"
    assert check["transformer_ref"] == ref("transformer", "x")
    db.execute("DELETE FROM SG_DEV_PWRTRANSFM_B")
    check = gateway.get_business_object(ref())["data"]["station_check"]
    assert check["transformer_station_status"] == "transformer_unresolved"
    assert check["transformer_ref"] is check["transformer_station_evidence"] is None


def test_missing_winding_does_not_invent_a_comparison(sample):
    gateway, _, _ = sample
    packet = gateway.get_business_object(ref(key="absent"))
    assert packet["status"] == "unavailable"
    assert packet["gaps"][0]["reason"] == "object_not_found"
    assert "station_check" not in packet["data"]
