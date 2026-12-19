import sqlite3

import pytest

from scripts import private_national_atlas as atlas


@pytest.fixture
def archive(tmp_path, monkeypatch):
    monkeypatch.setattr(atlas, "ROOT", tmp_path)
    db = sqlite3.connect(tmp_path / "atlas.sqlite3")
    db.executescript("""
        CREATE TABLE windows(id, method, metric, source, step, lo, hi, obj);
        CREATE TABLE samples(id, obj, stamp, value, quality);
        INSERT INTO windows VALUES (1,'grid','m','s',1,0,120000,'a'),
                                   (2,'grid','m','s',1,0,60000,'a'),
                                   (3,'grid','m','s',1,0,120000,'b');
        INSERT INTO samples VALUES (1,'a',0,'1','valid'), (1,'a',60000,'0','valid'),
                                   (2,'a',0,'3','valid');
    """)
    db.close()
    return dict(
        ids=[dict(sgDevId="a")], measType="m", dataSourceId="s", timeSpace=1, startTime=0, endTime=60000
    )


def read(params):
    return atlas.transport(dict(service="dcloud.bigdata.measure.test", method="grid", params=params), 1)[
        "body"
    ]["result"]


def test_full_task_never_switches_to_smaller_window(archive):
    assert read(archive)["a"][0]["value"] == "3"
    token = atlas.original_window.set((0, 120000))
    try:
        assert read(archive)["a"] == [dict(time=0, value="1", isNull=1)]
    finally:
        atlas.original_window.reset(token)
    assert read(dict(archive, startTime=60000, endTime=120000))["a"][0]["value"] == "0"


def test_empty_and_outside_are_distinct(archive):
    assert read(dict(archive, ids=[dict(sgDevId="b")])) == {"b": []}
    for change in (
        dict(ids=[dict(sgDevId="c")]),
        dict(timeSpace=5),
        dict(dataSourceId="x"),
        dict(endTime=180000),
        dict(startTime=1234),
    ):
        with pytest.raises(atlas.BridgeError):
            read(dict(archive, **change))


def test_record_filters_never_widen():
    q = dict(table="demo", columns=["ID"], filters=[dict(field="ID", op="eq", value="01")])
    assert atlas.request_key(q) == atlas.request_key(dict(q, page_size=5))
    assert atlas.request_key(q) != atlas.request_key(dict(q, filters=[]))


def test_replay_publication_does_not_widen_snapshot():
    from scripts.national_snapshot_contracts import registrations, replay_registrations

    def names(docs):
        return {tool["name"] for doc in docs for tool in doc["tools"]}

    published = replay_registrations()
    assert all(doc["metadata"]["data_environment"] == "historical_copy" for doc in published)
    assert {
        "query_national_model_records",
        "prepare_national_measurement_query",
        "read_national_measurements",
        "analyze_national_measurement_series",
    } <= names(published)
    assert names(registrations()) == {
        "discover_national_bus",
        "discover_national_measurements",
        "search_national_directory",
    }


@pytest.mark.parametrize("option", ["url", "token_file", "metadata_only", "offline_catalog_path"])
def test_replay_rejects_mixed_connections(option):
    from types import SimpleNamespace
    from epri_national_dispatch_bus import implementation

    config = {"private_replay_path": "unused", option: True}
    settings = SimpleNamespace(tool_connections={implementation.PROVIDER_ID: config})
    gateway = SimpleNamespace(catalog=SimpleNamespace(settings=settings))
    with pytest.raises(ValueError, match="isolated connection"):
        implementation.load(gateway, {"tools": []})
