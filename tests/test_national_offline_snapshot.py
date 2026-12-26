"""The snapshot publication must not open online providers or measurement history."""

import asyncio
import json
import sqlite3
from unittest.mock import patch

import pytest

from data_gateway.instance_context import InstanceContext
from data_gateway.toolset_runtime import ToolsetRuntime
from epri_national_dispatch_bus.offline_snapshot import TOOLS
from scripts.national_snapshot_contracts import registrations


@pytest.fixture
def offline(tmp_path):
    path = tmp_path / "dictionary #1.sqlite"
    rows = {
        "metrics": [
            dict(
                MEAS_ID="51032001",
                OBJ_ID="0101",
                TABLE_NAME_ENG="SG_DEV_GENERATOR_B",
                NAME_CHN="含低压分布式口径发受电有功功率",
            ),
            dict(
                MEAS_ID="solar", OBJ_ID="0101", TABLE_NAME_ENG="", NAME_CHN="光伏有功"
            ),
            dict(
                MEAS_ID="gen",
                OBJ_ID="1101",
                TABLE_NAME_ENG="SG_DEV_GENERATOR_B",
                NAME_CHN="发电机有功",
            ),
        ],
        "types": [dict(CODE="0101", NAME_CHN="电网")],
        "tables": [
            dict(
                TABLE_NAME_ENG="SG_CON_PWRGRID_B",
                TABLE_NAME_CHN="电网",
                OBJECT_CODE="0101",
            )
        ],
        "fields": [
            dict(
                TABLE_NAME_ENG="SG_CON_PWRGRID_B",
                PROPERTY_NAME_ENG="ID",
                PROPERTY_NAME_CHN="编码",
            )
        ],
    }
    with sqlite3.connect(path) as db:
        db.executescript("""CREATE TABLE snapshot(revision TEXT);
        INSERT INTO snapshot VALUES('rev1');
        CREATE TABLE national_manifest(payload TEXT);
        CREATE TABLE national_entries(kind TEXT,page INTEGER,position INTEGER,attributes TEXT,source_codes TEXT);""")
        db.execute(
            "INSERT INTO national_manifest VALUES (?)",
            (
                json.dumps(
                    dict(
                        finished_at="2026-12-07T00:00:00Z",
                        counts={k: len(v) for k, v in rows.items()},
                    )
                ),
            ),
        )
        for kind, items in rows.items():
            db.executemany(
                "INSERT INTO national_entries VALUES (?,1,?,?,?)",
                [(kind, i, json.dumps(row), "{}") for i, row in enumerate(items)],
            )
    contract = tmp_path / "tools.json"
    contract.write_text(
        json.dumps(dict(contract_version=1, registrations=registrations()))
    )
    cfg = tmp_path / "gateway.json"
    cfg.write_text(
        json.dumps(
            dict(
                toolset_sources=[str(contract)],
                tool_connections={
                    "epri-national-dispatch-bus": dict(
                        metadata_only=True,
                        offline_catalog_path=str(path),
                        offline_catalog_revision="rev1",
                    )
                },
            )
        )
    )
    with (
        patch(
            "epri_national_dispatch_bus.operations.HTTPBridge",
            side_effect=AssertionError("transport"),
        ),
        patch("socket.socket.connect", side_effect=AssertionError("network")),
    ):
        runtime = ToolsetRuntime(InstanceContext.from_file(cfg))
        assert runtime.published == TOOLS

        def call(tool, **args):
            result = asyncio.run(runtime.call(tool, args)).structuredContent
            assert result["provenance"]["source_requests"] == 0
            assert result["provenance"]["data_environment"] == "offline_snapshot"
            return result

        yield path, call


def test_offline_catalog_and_choices(offline):
    path, call = offline
    before = path.read_bytes()
    search = "search_national_directory"
    result = call(search, kind="metrics", table="SG_CON_PWRGRID_B", limit=1)["data"]
    assert result["reported_count"] == 2 and result["next_page"] == 2
    assert result["rows"][0]["catalog_table_mismatch"]
    assert result["snapshot"]["revision"] == "rev1"
    assert (
        call(search, kind="metrics", table="SG_CON_PWRGRID_B", limit=1, page_index=2)[
            "data"
        ]["rows"][0]["MEAS_ID"]
        == "solar"
    )
    assert call(search, kind="types", object_code="0101")["data"]["reported_count"] == 1
    assert (
        call(search, kind="tables", query="电网")["data"]["table_families"][0]["family"]
        == "_B"
    )
    assert (
        call(search, kind="fields", table="SG_CON_PWRGRID_B", query="ID")["data"][
            "reported_count"
        ]
        == 1
    )
    assert call(search, kind="metrics", query="absent")["data"]["reported_count"] == 0
    assert (
        len(call(search, kind="metrics", queries=["光伏", "发受"])["data"]["rows"]) == 2
    )
    rr = call(
        "discover_national_bus",
        business_goals=["负荷", "新能源渗透率"],
        object_name="安徽",
        business_scope="含低压分布式口径",
    )
    assert rr["status"] == "partial"
    assert "analyze_national_measurement_series" not in json.dumps(rr)
    assert rr["data"]["environment"] == "offline_snapshot"
    assert rr["data"]["business_resolutions"][0]["metric"]["MEAS_ID"] == "51032001"
    assert rr["data"]["business_resolutions"][1]["composite_guidance"][
        "components"
    ] == ["load", "wind", "solar"]
    assert rr["provenance"]["next_actions"][0]["arguments"]["queries"] == ["51032001"]
    assert "offline_object_directory_unavailable" in {g["reason"] for g in rr["gaps"]}
    m = call(
        "discover_national_measurements",
        method="PwrgridConMeasure",
        object_ids=["0101340000"],
        metric_ids=["51032001", "gen"],
    )
    assert m["data"]["batch_results"][0]["match_basis"] == "object_type_match"
    assert m["data"]["batch_summary"]["not_declared"] == 1
    assert m["status"] == "partial"
    assert path.read_bytes() == before


def test_fail_closed(offline):
    path, call = offline
    for tool, kwargs in [
        ("search_national_directory", dict(kind="metrics", access_mode="source")),
        ("discover_national_measurements", dict(lookup_source=True)),
    ]:
        assert (
            call(tool, **kwargs)["gaps"][0]["reason"]
            == "provider_source_access_disabled"
        )
    with sqlite3.connect(path) as db:
        db.execute("UPDATE snapshot SET revision='rev2'")
    assert (
        call("discover_national_bus")["gaps"][0]["reason"]
        == "dictionary_revision_changed"
    )
    path.unlink()
    assert (
        call("discover_national_bus")["gaps"][0]["reason"]
        == "dictionary_snapshot_unavailable"
    )
    assert not path.exists()


def test_live_daily_discovery_hints_do_not_leak_into_historical_publications():
    from scripts.national_snapshot_contracts import replay_registrations
    from epri_national_dispatch_bus.contracts import contract_directory
    from epri_national_dispatch_bus.daily_features import GRID_GOALS, PUBLISHED_GOALS

    def discovery_summary(docs, name="discover_national_bus"):
        return next(t["contract"]["capability_summary"] for doc in docs for t in doc["tools"]
                    if t["name"] == name)

    doc = json.loads((contract_directory() / "national_service_discovery.json").read_text())
    live = discovery_summary([doc])
    hints = "".join(live["applicable_questions"])
    assert all(goal in hints for goal in PUBLISHED_GOALS - GRID_GOALS)
    assert "日峰谷负荷" in hints and "调度口径" in live["prerequisites"][0]
    assert "分钟覆盖" in live["out_of_scope"][0]
    measurement = json.loads((contract_directory() / "national_measurement_data.json").read_text())
    binding = discovery_summary([measurement], "discover_national_measurements")
    assert "metric_ids" in binding["prerequisites"][0]
    assert "历史绑定" in binding["out_of_scope"][0]
    assert live["search_aliases"] and binding["search_aliases"]
    for docs in (registrations(), replay_registrations(), replay_registrations(model_transport=True)):
        assert "日特征" not in json.dumps(discovery_summary(docs), ensure_ascii=False)
        assert "主动查源" not in json.dumps(discovery_summary(docs, "discover_national_measurements"), ensure_ascii=False)
        for doc in docs:
            for tool in doc["tools"]:
                summary = tool["contract"].get("capability_summary", {})
                assert not {"prerequisites", "applicable_questions", "out_of_scope", "search_aliases"} & summary.keys()


def test_offline_contracts_only_offer_snapshot_routes():
    for registration in registrations():
        for tool in registration["tools"]:
            companions = tool["contract"]["capability_summary"]["companion_tools"]
            assert set(companions) == TOOLS - {tool["name"]}
            assert "lookup_source=true" not in tool["description"]
            assert "强制总线" not in tool["description"]


def test_grid_aliases_keep_input_and_offer_one_readonly_check(offline):
    _, call = offline
    goals = ["含低压分布发受电电力", "电网含低压分布式发受电电力", "光伏有功"]
    result = call("discover_national_bus", business_goals=goals, object_name="安徽电网")
    rows = result["data"]["business_resolutions"]
    assert [r["business_goal"] for r in rows] == goals
    assert [r["metric"]["MEAS_ID"] for r in rows] == ["51032001", "51032001", "solar"]
    assert all(r["state"] == "needs_object_snapshot" for r in rows)
    assert "prepare_national" not in json.dumps(result["data"]["business_map"])
    action, = result["provenance"]["next_actions"]
    assert action["tool"] == "search_national_directory"
    assert action["arguments"]["queries"] == ["51032001", "solar"]
    directory = call(action["tool"], **action["arguments"])
    assert directory["status"] == "ok"
    assert len(directory["data"]["rows"]) == 2
    assert not directory["provenance"]["next_actions"]
    for kwargs in ({"object_type": "发电机"}, {"business_scope": "全社会口径"}):
        other = call("discover_national_bus", business_goal=goals[0], **kwargs)
        assert "metric" not in other["data"]["business_resolution"]


def test_goal_summary_precedes_details_without_promoting_candidates(offline):
    _, call = offline
    data = call("discover_national_bus", object_name="安徽电网",
                business_goals=["含低压分布发受电电力", "新能源渗透率"])["data"]
    assert list(data)[0] == "business_resolution_summary"
    load, share = data["business_resolution_summary"]["items"]
    assert load["measurement_id"] == "51032001"
    assert load["name"] == "含低压分布式口径发受电有功功率"
    assert load["state"] == "needs_object_snapshot"
    assert share["state"] == "needs_component_selection"
    assert "measurement_id" not in share
    assert "business_regions" not in data["business_map"]
    assert call("discover_national_bus")["data"]["business_map"]["business_regions"]
    single = call("discover_national_bus", business_goal="光伏有功")["data"]
    assert single["business_resolution_summary"]["items"][0]["measurement_id"] == "solar"
