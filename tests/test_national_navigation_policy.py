"""No upstream allowed. A resolved concept is not authorization or a sampled window."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from epri_national_dispatch_bus.business_navigation import (
    resolve_business_queries, resolve_business_query,
)

WINDOW = dict(object_name="示例网", start_time="2025-01-01T00:00:00+08:00",
              end_time="2025-01-02T00:00:00+08:00")


def confirmed_source(**overrides):
    row = dict(data_source_id="s", status="verified_non_empty", verification_fresh=True, catalog_changed=False)
    return dict({"user_confirmation_recommended": False, "candidates": [row]}, **overrides)


class Directory:
    fingerprint = "fixture"

    def __init__(self, point=None):
        self.calls = []
        self.point = point
        self.lookup = Mock(return_value=point)

    def measurements(self):
        atlas = SimpleNamespace(build_data_source_choice_point=self.lookup)
        return SimpleNamespace(binding_atlas=atlas if self.point is not None else None,
                               resolve_default_metric=lambda *args: [])

    def query_model_records(self, *args, **kwargs):
        self.calls.append("object")
        return dict(rows=[dict(NAME="示例网", ID="0101000011")], reported_count=1)

    def search_directory(self, *args, **kwargs):
        self.calls.append("metric")
        return dict(rows=[
            dict(MEAS_ID="555", NAME_CHN="调度口径风电有功功率", TABLE_NAME_ENG="SG_CON_PWRGRID_B"),
            dict(MEAS_ID="666", NAME_CHN="含低压分布式口径光伏有功功率", TABLE_NAME_ENG="SG_CON_PWRGRID_B"),
        ])


@pytest.mark.parametrize("invalid", [
    {"business_scopes": ["调度口径"]},
    {"business_scope": "调度口径", "business_scopes": [None, None]},
    {"business_scopes": [None, "直调口径"]},
    {"sample_minutes": 7},
    {"start_time": None},
    {"end_time": WINDOW["start_time"]},
    {"choice_page_size": 0},
])
def test_validate_entire_batch_before_first_directory_read(invalid):
    bus = Directory()
    with pytest.raises(ValueError):
        resolve_business_queries(bus, ["风电", "全社会负荷"], **{**WINDOW, **invalid})
    assert bus.calls == []


def test_conflict_is_decided_before_history_and_isolated_in_mixed_batch():
    bus = Directory(confirmed_source())
    result = resolve_business_queries(bus, ["555", "666"], **WINDOW, business_scope="调度口径")
    assert bus.lookup.call_count == 1
    assert [a["arguments"]["metric_id"] for a in result["next_actions"]] == ["555"]
    assert result["summary"]["unresolved"] == 1
    bad = result["resolutions"][1]
    assert bad["state"] == "needs_metric_disambiguation" and not bad["next_actions"]
    assert not bad["data_coverage_verified"] and "source_recommendation" not in bad


@pytest.mark.parametrize("preferred, recommended", [(None, "ghost"), ("other", "s")])
def test_source_recommendation_must_match_eligible_set_and_preference(preferred, recommended):
    bus = Directory(confirmed_source(kind="data_source", recommended_option_id=recommended))
    row = resolve_business_query(bus, "555", **WINDOW, preferred_data_source_id=preferred)
    assert row["state"] == "needs_data_source_selection"
    assert row["next_actions"] == [] and "source_recommendation" not in row
    assert row["choice_points"][-1]["recommended_option_id"] is None


def test_preference_cannot_be_silently_dropped_without_atlas():
    row = resolve_business_query(Directory(), "555", **WINDOW, preferred_data_source_id="other")
    assert row["state"] == "needs_data_source_selection"
    assert row["next_actions"] == []


def test_identical_goals_do_not_issue_duplicate_prepare_or_duplicate_reads():
    bus = Directory(confirmed_source())
    result = resolve_business_queries(bus, ["555", "555"], **WINDOW)
    assert len(result["resolutions"]) == 2
    assert bus.calls == ["object", "metric"] and bus.lookup.call_count == 1
    assert len(result["next_actions"]) == 1
    result["resolutions"][1]["missing_inputs"].append("sentinel")
    assert result["resolutions"][0]["missing_inputs"] == []


@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize("samples,state,actions", [
    ([], "incomplete", 0),
    ([("s", 0), ("s", 0)], "incomplete", 0),
    ([("s", 0), ("s", 1)], "complete", 1),
    ([("s", 0), ("s", 1), ("t", 0), ("t", 1)], "ambiguous", 0),
])
def test_window_verdict_supersedes_directory_actions(tmp_path, monkeypatch, batch, samples, state, actions):
    import sqlite3
    from epri_national_dispatch_bus.private_replay import NationalBus, ReplayBus, millis

    def reject(*args):
        pytest.fail("replay contacted upstream")

    bus = ReplayBus(dict(state_path=tmp_path / "state"), call=reject)
    bus.archive = tmp_path
    args = {**WINDOW, "end_time": "2025-01-01T00:02:00+08:00"}
    row = resolve_business_query(Directory(), "555", **args)
    result = {"business_resolutions": [row]} if batch else {"business_resolution": row}
    result["next_actions"] = row["next_actions"]
    monkeypatch.setattr(NationalBus, "discover", lambda *_a, **_kw: result)
    start = millis(args["start_time"])
    with sqlite3.connect(tmp_path / "atlas.sqlite3") as conn:
        conn.executescript("""
            create table windows(source,id,method,obj,metric,step,lo,hi);
            create table samples(id,obj,stamp,quality,value);
        """)
        for source in {s for s, _ in samples}:
            conn.execute("insert into windows values (?,?,?,?,?,?,?,?)",
                         (source, source, "PwrgridConMeasure", "0101000011", "555", 1, start, start+120000))
        for source, minute in samples:
            conn.execute("insert into samples values (?,?,?,?,?)",
                         (source, "0101000011", start + minute*60000, "valid", 0))
    data = bus.discover(**args)
    assert data["window_check"]["state"] == state
    assert len(data["next_actions"]) == actions and row["next_actions"] == []
    if actions:
        assert data["next_actions"][0]["arguments"]["data_source_id"] == "s"
    else:
        assert data["gaps"][-1]["reason"] == "offline_window_" + state


def test_protected_and_unpublished_actions_cannot_leak_through_nested_previews():
    from epri_national_dispatch_bus.navigation_policy import finalize_navigation
    for protected in (False, True):
        data = {"business_resolutions": [
            {"next_actions": [{"tool": "visible", "arguments": {}}, {"tool": "disabled", "arguments": {}}]},
            {"state": "needs_component_selection", "missing_inputs": ["component_metrics"]},
        ]}
        prov = {"next_actions": [{"tool": "visible", "arguments": {}}]}
        finalize_navigation(data, prov, protected=protected)
        assert prov["navigation"] == {
            "schema": "gateway-navigation/1", "decision": "stop" if protected else "review",
            "repeat_same_input": False, "requires_choice": True, "action_count": int(not protected),
        }
        assert data["business_resolutions"][0]["next_actions"] == prov["next_actions"]


def test_public_handler_rejects_changed_revision_and_distinguishes_scope_choice(tmp_path, monkeypatch):
    import asyncio
    import json
    from pathlib import Path
    from data_gateway.instance_context import InstanceContext
    from data_gateway.toolset_runtime import ToolsetRuntime
    from epri_national_dispatch_bus import directory_projection
    from epri_national_dispatch_bus.operations import NationalBus
    from epri_national_dispatch_bus.source import HTTPBridge

    root = Path(__file__).resolve().parents[1]
    contracts = root / "providers/epri-national-dispatch-bus/contracts"
    config = tmp_path / "config.json"
    config.write_text(json.dumps(dict(
        toolset_sources=[str(contracts / (k + ".json")) for k in (
            "national_service_discovery", "national_measurement_data")],
        tool_connections={"epri-national-dispatch-bus": dict(
            state_path=str(tmp_path / "state"), token_file=str(config),
            url="http://fixture.invalid", source_fingerprint="synthetic")},
    )))
    monkeypatch.setattr(HTTPBridge, "call", lambda *a: pytest.fail("no remote allowed"))
    db = Directory()
    monkeypatch.setattr(NationalBus, "query_model_records", lambda _, *a, **kw: db.query_model_records(*a, **kw))
    monkeypatch.setattr(NationalBus, "search_directory", lambda _, *a, **kw: db.search_directory(*a, **kw))
    runtime = ToolsetRuntime(InstanceContext.from_file(config))

    async def call(**goals):
        reply = await runtime.call("discover_national_bus", {**WINDOW, **goals})
        return reply.structuredContent

    async def run():
        for args, expected in [
            (dict(business_goal="666"), "clarify"),
            (dict(business_goals=["555", "666"]), "review"),
            (dict(business_goal="555"), "ready"),
        ]:
            packet = await call(business_scope="调度口径", **args)
            prov = packet["provenance"]
            assert prov["navigation"]["decision"] == expected
            assert prov["navigation"]["action_count"] == len(prov["next_actions"]) == int(expected != "clarify")
            assert prov["source_requests"] == 0
        rev = iter(["first", "changed"])
        monkeypatch.setattr(directory_projection, "national_catalog_revision", lambda *a, **kw: next(rev))
        packet = await call(business_goal="555")
        assert packet["status"] == "error" and packet["data"]["code"] == "revalidation_required"
        assert not packet["provenance"].get("next_actions")

    asyncio.run(run())


def test_published_projection_preserves_only_exact_offers_and_never_upgrades_partial_selection():
    from data_gateway.toolset_runtime import ToolsetRuntime
    from epri_national_dispatch_bus.navigation_policy import finalize_navigation

    provider = {"provider_id": "fixture"}
    def tool(name, tool_id):
        return SimpleNamespace(
            definition=SimpleNamespace(name=name, tool_id=tool_id), provider_metadata=provider,
            input_validator=lambda: SimpleNamespace(validate=validate),
        )

    def validate(arguments):
        if arguments.get("disabled"):
            raise ValueError("disabled")

    current = tool("discovery", "discovery")
    catalog = SimpleNamespace(tools={"active": tool("active", "do"), "hidden": tool("hidden", "hidden")},
                              published={"active"})
    valid = {"tool": "do", "arguments": {"flag": 1}}
    stale = {"tool": "do", "arguments": {"flag": True}}
    disabled = {"tool": "do", "arguments": {"disabled": True}}
    hidden = {"tool": "hidden", "arguments": {}}
    data = {"business_resolution": {"next_actions": [stale, valid, disabled, hidden]}}
    provenance = {"next_actions": [valid, disabled, hidden], "next_action_scope": "provider"}
    finalize_navigation(data, provenance)
    assert len(data["business_resolution"]["next_actions"]) == 3
    packet = ToolsetRuntime._resolve_next_actions(
        catalog, current, {"data": data, "provenance": provenance}
    ).structuredContent
    published = packet["provenance"]
    assert published["next_actions"] == [{"tool": "active", "arguments": {"flag": 1}}]
    assert published["navigation"]["action_count"] == 1
    assert published["navigation"]["decision"] == "review"
    assert len(packet["data"]["business_resolution"]["next_actions"]) == 1
    assert packet["data"]["business_resolution"]["next_actions"] == published["next_actions"]

    catalog.published.clear()
    provenance.update(next_actions=[valid], next_action_scope="provider")
    finalize_navigation(data, provenance)
    closed = ToolsetRuntime._resolve_next_actions(
        catalog, current, {"data": data, "provenance": provenance}
    ).structuredContent
    assert closed["provenance"]["navigation"]["decision"] == "stop"
    assert closed["provenance"]["navigation"]["action_count"] == 0


@pytest.mark.parametrize("field,value", [
    ("status", "empty"), ("catalog_changed", True), ("verification_fresh", False),
    ("status", None), ("catalog_changed", None), ("verification_fresh", None),
    ("user_confirmation_recommended", True), ("user_confirmation_recommended", None),
    ("duplicate", True),
])
def test_confirmation_or_stale_history_never_issues_a_prepare(field, value):
    point = confirmed_source(recommended_option_id="s")
    candidate = point["candidates"][0]
    if field == "duplicate":
        point["candidates"].append(dict(candidate, verification_fresh=False))
    else:
        target = point if field == "user_confirmation_recommended" else candidate
        if value is None:
            del target[field]
        else:
            target[field] = value
    row = resolve_business_query(Directory(point), "555", **WINDOW)
    assert row["state"] == "needs_data_source_selection"
    assert not row["next_actions"]


@pytest.mark.parametrize("basis", ["historical_habit", "province_prefix_preference", "explicit_preference"])
def test_ranked_multi_source_proposal_cannot_become_unique_through_pagination(basis):
    from epri_national_dispatch_bus.navigation_policy import navigation_receipt
    point = confirmed_source(kind="data_source", ranking_basis=basis, recommended_option_id="s")
    point["candidates"].append(dict(point["candidates"][0], data_source_id="t"))
    preferred = "s" if basis == "explicit_preference" else None
    row = resolve_business_query(Directory(point), "555", **WINDOW, choice_page_size=1,
                                 preferred_data_source_id=preferred)
    assert row["next_actions"][0]["arguments"]["data_source_id"] == "s"
    data = {"business_resolution": row, "choice_points": row["choice_points"]}
    nav = navigation_receipt(data, row["next_actions"])
    assert nav["decision"] == ("ready" if preferred else "review")
    assert nav["requires_choice"] is (preferred is None)


@pytest.mark.parametrize("metric_id", [None, "", "  "])
def test_missing_metric_identity_never_reaches_history(metric_id):
    bus = Directory(dict(candidates=[dict(data_source_id="s")]))
    bus.search_directory = lambda *a, **kw: dict(rows=[
        dict(MEAS_ID=metric_id, NAME_CHN="示例量测", TABLE_NAME_ENG="SG_CON_PWRGRID_B"),
    ])
    row = resolve_business_query(bus, "示例量测", **WINDOW)
    assert not row["next_actions"] and not row.get("metric_owner")
    assert "unique_applicable_metric" in row["missing_inputs"]
    bus.lookup.assert_not_called()


def _write_renamed_national_config(tmp_path, renames):
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    contracts = root / "providers/epri-national-dispatch-bus/contracts"
    sources = []
    for key in ("national_service_discovery", "national_measurement_data"):
        doc = json.loads((contracts / (key + ".json")).read_text())
        for tool in doc["tools"]:
            if tool["name"] in renames:
                tool["name"] = renames[tool["name"]]
        target = tmp_path / (key + ".json")
        target.write_text(json.dumps(doc, ensure_ascii=False))
        sources.append(str(target))
    config = tmp_path / "config.json"
    config.write_text(json.dumps(dict(
        toolset_sources=sources,
        tool_connections={"epri-national-dispatch-bus": dict(
            state_path=str(tmp_path / "state"), token_file=str(config),
            url="http://fixture.invalid", source_fingerprint="synthetic")},
    )))
    return config


def test_renamed_published_tools_survive_full_manager_navigation_and_rewrite_previews(tmp_path, monkeypatch):
    import asyncio
    from data_gateway.instance_context import InstanceContext
    from data_gateway.toolset_management import ToolsetManagement
    from epri_national_dispatch_bus.operations import NationalBus
    from epri_national_dispatch_bus.source import HTTPBridge

    renamed = "national__discover_national_measurements"
    config = _write_renamed_national_config(tmp_path, {"discover_national_measurements": renamed})
    monkeypatch.setattr(HTTPBridge, "call", lambda *a: pytest.fail("no remote allowed"))
    db = Directory()
    monkeypatch.setattr(NationalBus, "query_model_records", lambda _, *a, **kw: db.query_model_records(*a, **kw))
    monkeypatch.setattr(NationalBus, "search_directory", lambda _, *a, **kw: db.search_directory(*a, **kw))
    manager = ToolsetManagement(InstanceContext.from_file(config), tmp_path / "mgmt")

    async def call():
        reply = await manager.runtime.call("discover_national_bus", {
            **WINDOW, "business_goal": "555", "business_scope": "调度口径",
        })
        return reply.structuredContent

    packet = asyncio.run(call())
    prov = packet["provenance"]
    assert prov["navigation"]["decision"] == "ready"
    assert prov["navigation"]["action_count"] == 1
    assert prov["next_actions"][0]["tool"] == renamed
    assert packet["data"]["business_resolution"]["next_actions"][0]["tool"] == renamed

    manager.runtime.published.discard(renamed)
    stopped = asyncio.run(call())
    assert stopped["provenance"]["navigation"]["decision"] == "stop"
    assert stopped["provenance"]["navigation"]["action_count"] == 0
    assert stopped["provenance"]["next_actions"] == []
    assert stopped["data"]["business_resolution"]["next_actions"] == []


def test_project_navigation_tolerates_explicit_null_collection_fields():
    from data_gateway.navigation import project_navigation

    action = {"tool": "do", "arguments": {"x": 1}}
    data = {"business_resolution": {"next_actions": [action]}, "business_resolutions": None, "batch_results": None}
    provenance = {
        "next_actions": [action],
        "navigation": {
            "schema": "gateway-navigation/1", "decision": "ready",
            "repeat_same_input": False, "requires_choice": False, "action_count": 1,
        },
    }
    project_navigation(data, provenance, [(action, {"tool": "renamed", "arguments": {"x": 1}})])
    assert provenance["next_actions"] == [{"tool": "renamed", "arguments": {"x": 1}}]
    assert data["business_resolution"]["next_actions"] == [{"tool": "renamed", "arguments": {"x": 1}}]


def test_renamed_national_tools_update_directory_facts_and_source_access_resources(tmp_path):
    import asyncio
    import json
    from data_gateway.server import create_server
    from data_gateway.service import Gateway
    from epri_national_dispatch_bus.directory_catalog import normalized

    renamed_search = "national__search_national_directory"
    config = _write_renamed_national_config(tmp_path, {"search_national_directory": renamed_search})
    gw = Gateway.from_file(config)
    server = create_server(gw)
    bus = gw._national_bus_provider
    assert bus is not None
    cat = bus.directory_catalog()
    row = normalized("metrics", dict(
        OBJ_ID="0101", TABLE_NAME_ENG="SG_CON_PWRGRID_B",
        MEAS_ID="51032001", NAME_CHN="示例电网有功功率",
    ), {})
    with cat.db() as db:
        db.execute("INSERT INTO targets(key,active,updated) VALUES('dictionary:metrics','gen1',0)")
        db.execute("INSERT INTO atlas_metrics VALUES('gen1','51032001',?)", (json.dumps(row),))

    async def read_resources():
        facts = json.loads(list(await server.read_resource("gateway://directory-facts/v1"))[0].content)
        access = json.loads(list(await server.read_resource("gateway://source-access/v1"))[0].content)
        return facts, access

    facts, access = asyncio.run(read_resources())
    assert any(m["measurement_id"] == "51032001" for m in facts.get("metrics", []))
    assert renamed_search in access["protected_tools"]
    assert "search_national_directory" not in access["protected_tools"]
