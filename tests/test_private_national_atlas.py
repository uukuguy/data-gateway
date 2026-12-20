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


@pytest.fixture
def replay_bus(tmp_path):
    import asyncio
    import json
    import time
    from epri_national_dispatch_bus import private_replay as replay
    from epri_national_dispatch_bus.operations import NationalBus

    root = tmp_path / "replay"
    root.mkdir()
    now = time.time()
    gen = "gen1"
    defaults = {
        "version": "test-defaults-v1",
        "entries": [
            {
                "key": "generator.active_power",
                "aliases": ["有功功率"],
                "method": "GeneratorDevMeasure",
                "metric_id": "00002001",
                "name": "发电机有功",
            }
        ],
    }

    init_bus = NationalBus({"state_path": str(tmp_path / "init")}, call=replay.blocked)
    catalog_init = init_bus.directory_catalog()
    with catalog_init.db() as db:
        db.executescript(
            """
            CREATE TABLE windows(id INTEGER, method, metric, source, step, lo, hi, obj);
            CREATE TABLE samples(id INTEGER, obj, stamp INTEGER, value, quality);
            CREATE TABLE manifest(defaults, digest);
            """
        )
        db.execute("INSERT INTO manifest VALUES(?,?)", (json.dumps(defaults), "digest-v1"))
        db.execute("INSERT OR REPLACE INTO settings VALUES('policy', ?)", (json.dumps({"enabled": True}),))

        targets = [
            "dictionary:tables",
            "dictionary:types",
            "dictionary:fields",
            "dictionary:metrics",
            "model:SG_CON_PWRGRID_B",
            "model:SG_CON_PLANT_B",
            "model:SG_DEV_GENERATOR_B",
        ]
        for target in targets:
            db.execute(
                "INSERT INTO targets VALUES(?, ?, NULL, 0, 1, ?, 'idle', 0, NULL, 200)",
                (target, gen, now),
            )

        rows = [
            (
                "dictionary:tables",
                "SG_CON_PLANT_B",
                {
                    "object_id": "SG_CON_PLANT_B",
                    "name": "电厂基本信息",
                    "table": "SG_META_TABLE",
                    "attributes": {"TABLE_NAME_ENG": "SG_CON_PLANT_B", "TABLE_NAME_CHN": "电厂基本信息", "OBJECT_CODE": "0111"},
                    "source_codes": {"TABLE_NAME_ENG": "SG_CON_PLANT_B"},
                    "missing_translation_fields": [],
                },
            ),
            (
                "dictionary:types",
                "0111",
                {
                    "object_id": "0111",
                    "name": "电厂",
                    "table": "SG_META_OBJECT",
                    "attributes": {"CODE": "0111", "NAME_CHN": "电厂", "NAME_ENG": "PLANT"},
                    "source_codes": {"CODE": "0111"},
                    "missing_translation_fields": [],
                },
            ),
            (
                "dictionary:fields",
                json.dumps(["SG_CON_PLANT_B", "NAME", None, None, None], ensure_ascii=False),
                {
                    "object_id": "NAME",
                    "name": "名称",
                    "table": "SG_META_PROPERTY",
                    "attributes": {"TABLE_NAME_ENG": "SG_CON_PLANT_B", "PROPERTY_NAME_ENG": "NAME", "PROPERTY_NAME_CHN": "名称"},
                    "source_codes": {"TABLE_NAME_ENG": "SG_CON_PLANT_B", "PROPERTY_NAME_ENG": "NAME"},
                    "missing_translation_fields": [],
                },
            ),
            (
                "dictionary:metrics",
                json.dumps(["SG_DEV_GENERATOR_B", "00002001", None, None, None], ensure_ascii=False),
                {
                    "object_id": "00002001",
                    "name": "发电机有功",
                    "table": "SG_SYS_MEAS_B",
                    "attributes": {
                        "TABLE_NAME_ENG": "SG_DEV_GENERATOR_B",
                        "MEAS_ID": "00002001",
                        "OBJ_ID": "1101",
                        "NAME_CHN": "发电机有功",
                    },
                    "source_codes": {"TABLE_NAME_ENG": "SG_DEV_GENERATOR_B", "MEAS_ID": "00002001", "OBJ_ID": "1101"},
                    "missing_translation_fields": [],
                },
            ),
            (
                "dictionary:metrics",
                json.dumps(["SG_CON_PWRGRID_B", "51032001", None, None, None], ensure_ascii=False),
                {
                    "object_id": "51032001",
                    "name": "电网含低压分布发受电电力",
                    "table": "SG_SYS_MEAS_B",
                    "attributes": {
                        "TABLE_NAME_ENG": "SG_CON_PWRGRID_B",
                        "MEAS_ID": "51032001",
                        "OBJ_ID": "0101",
                        "NAME_CHN": "电网含低压分布发受电电力",
                    },
                    "source_codes": {"TABLE_NAME_ENG": "SG_CON_PWRGRID_B", "MEAS_ID": "51032001", "OBJ_ID": "0101"},
                    "missing_translation_fields": [],
                },
            ),
            (
                "model:SG_CON_PWRGRID_B",
                "0101340000",
                {
                    "object_id": "0101340000",
                    "name": "安徽电网",
                    "table": "SG_CON_PWRGRID_B",
                    "attributes": {"ID": "0101340000", "NAME": "安徽电网", "PARENT_ID": "华东电网", "LEVEL": "3", "MANAGER": "安徽省公司", "TABLE_NAME_ENG": "SG_CON_PWRGRID_B"},
                    "source_codes": {"ID": "0101340000", "NAME": "安徽电网", "PARENT_ID": "0101990101"},
                    "missing_translation_fields": [],
                },
            ),
            (
                "model:SG_CON_PLANT_B",
                "01111300000001",
                {
                    "object_id": "01111300000001",
                    "name": "张河湾",
                    "table": "SG_CON_PLANT_B",
                    "attributes": {"ID": "01111300000001", "NAME": "张河湾", "DCC_ID": "国调", "CONNECTIVE_PG_ID": "华北电网", "TABLE_NAME_ENG": "SG_CON_PLANT_B"},
                    "source_codes": {"ID": "01111300000001", "NAME": "张河湾", "CONNECTIVE_PG_ID": "0101990102"},
                    "missing_translation_fields": [],
                },
            ),
            (
                "model:SG_DEV_GENERATOR_B",
                "110113000000000003",
                {
                    "object_id": "110113000000000003",
                    "name": "#1发电机",
                    "table": "SG_DEV_GENERATOR_B",
                    "attributes": {"ID": "110113000000000003", "NAME": "#1发电机", "ST_ID": "张河湾", "TABLE_NAME_ENG": "SG_DEV_GENERATOR_B"},
                    "source_codes": {"ID": "110113000000000003", "NAME": "#1发电机", "ST_ID": "01111300000001"},
                    "missing_translation_fields": [],
                },
            ),
            (
                "model:SG_DEV_GENERATOR_B",
                "110113000000000004",
                {
                    "object_id": "110113000000000004",
                    "name": "#2发电机",
                    "table": "SG_DEV_GENERATOR_B",
                    "attributes": {"ID": "110113000000000004", "NAME": "#2发电机", "ST_ID": "张河湾", "TABLE_NAME_ENG": "SG_DEV_GENERATOR_B"},
                    "source_codes": {"ID": "110113000000000004", "NAME": "#2发电机", "ST_ID": "01111300000001"},
                    "missing_translation_fields": [],
                },
            ),
        ]
        for target, identity, payload in rows:
            db.execute(
                "INSERT INTO records VALUES(?, ?, ?, ?)",
                (target, gen, identity, json.dumps(payload, ensure_ascii=False)),
            )
    catalog_init.atlas()
    import shutil

    shutil.copy2(catalog_init.path, root / "atlas.sqlite3")
    state = tmp_path / "state"
    state.mkdir()
    bus = replay.create_bus(state, root)
    bus._run = lambda coro: asyncio.run(coro)
    return bus


def test_replay_zero_hit_directory_and_model_do_not_call_live(replay_bus):
    from epri_national_dispatch_bus.source import BridgeError

    for kind in ("tables", "types", "fields", "metrics"):
        res = replay_bus.search_directory(kind, query="NONEXISTENT_XYZ", access_mode="auto")
        assert res["rows"] == []
        assert res["reported_count"] == 0
        assert res["source_accessed"] is False

    mres = replay_bus.query_model_records(
        "container", "SG_CON_PLANT_B", ["ID", "NAME"], filters={"NAME": "NONEXISTENT_PLANT"}
    )
    assert mres["rows"] == []
    assert mres["reported_count"] == 0
    assert mres["source_accessed"] is False

    with pytest.raises(BridgeError, match="provider_offline_and_cache_unconfirmed"):
        replay_bus.query_model_records("container", "SG_CON_SECTION_B", ["ID", "NAME"])

    with pytest.raises(BridgeError, match="provider_offline_and_cache_unconfirmed"):
        replay_bus.query_model_records("container", "SG_CON_PLANT_B", ["ID", "UNINDEXED_COL"])


def test_replay_discover_unmatched_object_and_plant_group(replay_bus):
    miss_gen = replay_bus.discover(object_type="发电机", object_name="不存在发电机", business_goal="有功功率")
    assert miss_gen["business_resolution"]["state"] == "needs_object_disambiguation"

    miss_grid = replay_bus.discover(
        object_type="电网", object_name="不存在电网", business_goal="51032001"
    )
    assert miss_grid["business_resolution"]["state"] == "needs_object_disambiguation"

    plant_group = replay_bus.discover(
        object_type="发电机",
        plant_name="张河湾",
        business_goal="有功功率",
        start_time="2026-12-19T00:00:00+08:00",
        end_time="2026-12-20T00:00:00+08:00",
        sample_minutes=15,
    )
    assert plant_group["group_summary"]["total_members"] == 2
    assert plant_group["group_summary"]["resolved_members"] == 2
    assert plant_group["object_group"]["state"] == "actions_ready"
    assert len(plant_group["next_actions"]) == 1
    assert plant_group["next_actions"][0]["arguments"]["object_ids"] == [
        "110113000000000003",
        "110113000000000004",
    ]


def test_replay_offline_wrapper_still_blocks_source_access():
    import asyncio
    from epri_national_dispatch_bus.private_replay import offline

    @offline
    async def dummy(**kwargs):
        return {"provenance": {}}

    with pytest.raises(ValueError, match="离线测试禁止访问实时来源"):
        asyncio.run(dummy(access_mode="source"))
