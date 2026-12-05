import asyncio

import pytest

from data_gateway.dynamic_slice import DynamicSlice


def test_business_series_resolves_two_objects_without_reading_measurements():
    async def run():
        calls = []

        async def read(tool, args):
            calls.append(tool)
            if tool == "find_business_objects":
                return {"status": "ok", "data": {"objects": [{"name": args["name"], "object_ref": {"object_id": args["name"]}}]}}
            return {"status": "ok", "data": {"metrics": [{"query_options": [{"metric_ref": args["object_ref"]}]}]}}

        plan = await DynamicSlice(read).prepare("series", "发受有功", "grid", ["北京", "江苏"],
                                              "2025-06-10T00:00:00+08:00", "2025-06-10T01:00:00+08:00")
        assert len(plan["reads"]) == 2
        assert calls == ["find_business_objects", "list_object_metrics"] * 2

    asyncio.run(run())


def test_bus_records_bind_native_scope_for_count_and_read():
    from data_gateway.dynamic_slice import bus_record_binding, bus_count_request
    for provider in ("epri-service-bus", "epri-national-dispatch-bus"):
        internal = provider == "epri-service-bus"
        reader, args = bus_record_binding(provider, "PLANT_B", ["ID", "TYPE"], {"AREA": "03"},
                                          "prod" if internal else None, None if internal else "generation")
        tool, params = bus_count_request(reader, args, "TYPE")
        if internal:
            assert tool == "prepare_bus_query"
            assert params["tables"] == {"t": "PLANT_B"} and params["source"] == "prod"
            assert params["query"]["where"] == [{"column": "t.AREA", "op": "eq", "value": "03"}]
            assert params["query"]["group_by"] == ["t.TYPE"]
        else:
            assert tool == "prepare_national_query"
            assert params["domain"] == "generation" and params["table"] == "PLANT_B"
            assert params["filters"] == [{"field": "AREA", "op": "eq", "value": "03"}]
            assert params["columns"] == params["group_by"] == ["TYPE"]


@pytest.mark.parametrize("publish_results", [True, False])
def test_intranet_bus_slice_actions_follow_source_pages_and_query_ref(tmp_path, monkeypatch, publish_results):
    import json
    from pathlib import Path
    from data_gateway.contracts import result
    from data_gateway.server import create_server
    from data_gateway.service import Gateway
    from data_gateway.toolset_runtime import ToolsetRuntime, as_result

    root = Path(__file__).resolve().parents[1]
    sources = []
    for name in ("epri_measurement_data", "epri_service_discovery", "epri_structured_query"):
        path = tmp_path / (name + ".json")
        doc = json.loads((root / "src/data_gateway/assets/toolsets/defaults" / path.name).read_text())
        doc["enabled"] = True
        if not publish_results:
            doc["tools"] = [tool for tool in doc["tools"] if tool["name"] != "read_measurement_result"]
        path.write_text(json.dumps(doc))
        sources.append(str(path))
    config = tmp_path / "gateway.json"
    settings = {"toolset_sources": sources, "data_environment": "fixture"}
    for file in ("epri-service-bus.production-models.example.json", "epri-service-bus.autonomous-queries.example.json"):
        settings.update(json.loads((root / "config/providers" / file).read_text()))
    models = settings["service_bus_models"]
    models["offline"] = {**next(iter(models.values())), "enabled": False}
    config.write_text(json.dumps(settings))
    monkeypatch.setenv("DATA_GATEWAY_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DATA_GATEWAY_ENABLE_DERIVED_PREVIEW", "1")
    server = create_server(Gateway.from_file(config))
    calls = []

    async def native(runtime, name, args):
        calls.append((name, args))
        if name == "discover_bus_models":
            data = {"sources": {"prod": {"tables": {"BUS_B": {"label": "母线", "columns": ["ID"]}}}}}
            data["sources"]["offline"] = {**data["sources"]["prod"], "enabled": False}
        elif name == "prepare_bus_query":
            data = {"query_ref": "prepared"}
        else:
            data = {"rows": [{"ID": str(args.get("page_index", 1))}], "next_page": 2 if args.get("page_index", 1) == 1 else None}
        return as_result(result("ok", data))

    monkeypatch.setattr(ToolsetRuntime, "call", native)

    async def run():
        async def follow(action):
            packet = (await server.call_tool(action["tool"], action["arguments"])).structuredContent
            assert packet["data"] is not None, packet["gaps"]
            return packet["data"]
        reply = await follow({"tool": "prepare_slice_view", "arguments": {"provider_id": "epri-service-bus", "query": "母线"}})
        assert [item["source"] for item in reply["candidates"]] == ["prod"]
        bound = await follow(reply["next_actions"][0])
        binding = bound["next_actions"][0]
        denied = await server.call_tool(binding["tool"], {**binding["arguments"], "bus_source": "offline"})
        assert denied.structuredContent["status"] == "error"
        plan = await follow(binding)
        assert all(name == "discover_bus_models" for name, _ in calls)
        page = await follow(plan["actions"]["read"])
        last = await follow(page["next_page"])
        assert last["next_page"] is None and last["rows"] == [{"ID": "2"}]
        if not publish_results:
            assert "count" not in plan["actions"]
            denied = await server.call_tool("analyze_dynamic_slice", {"plan_ref": plan["plan_ref"]})
            assert denied.structuredContent["status"] == "error"
            assert all(name != "prepare_bus_query" for name, _ in calls)
            return
        aggregate = await follow(plan["actions"]["count"])
        assert aggregate["next_action"] == {"tool": "execute_bus_query", "arguments": {"query_ref": "prepared"}}
        validated = await follow(plan["prepare_reuse"])
        saved = await follow(validated["next_action"])
        detail = await follow(saved["analysis_entry"])
        again = await follow(detail["analysis_actions"][0])
        assert again["provider_id"] == "epri-service-bus"
        assert again["actions"]["count"]["tool"] == "analyze_dynamic_slice"
    asyncio.run(run())


def test_intranet_bus_series_dynamic_slice_uses_production_tools(tmp_path, monkeypatch):
    import json
    from pathlib import Path
    from data_gateway.server import create_server
    from data_gateway.service import Gateway

    root = Path(__file__).resolve().parents[1]
    sources = []
    for name in ("epri_measurement_data", "epri_service_discovery"):
        path = tmp_path / (name + ".json")
        doc = json.loads((root / "src/data_gateway/assets/toolsets/defaults" / path.name).read_text())
        doc["enabled"] = True
        path.write_text(json.dumps(doc))
        sources.append(str(path))
    config = tmp_path / "gateway.json"
    settings = {"toolset_sources": sources, "data_environment": "fixture"}
    for file in ("epri-service-bus.production-models.example.json", "epri-service-bus.production-measurements.example.json"):
        settings.update(json.loads((root / "config/providers" / file).read_text()))
    config.write_text(json.dumps(settings))
    monkeypatch.setenv("DATA_GATEWAY_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DATA_GATEWAY_ENABLE_DERIVED_PREVIEW", "1")
    server = create_server(Gateway.from_file(config))

    async def run():
        packet = (await server.call_tool("prepare_dynamic_slice", {
            "kind": "series", "provider_id": "epri-service-bus",
            "metric": "备用", "object_type": "grid", "names": ["北京电网"],
        })).structuredContent
        assert packet["status"] == "ok", packet["gaps"]
        assert packet["data"]["next_actions"] == [{"tool": "discover_production_measurements", "arguments": {}}]
        assert "prepare_production_measurement_query" in packet["data"]["workflow"]
        assert "fetch_production_measurements" in packet["data"]["workflow"]

        scoped = (await server.call_tool("prepare_dynamic_slice", {
            "kind": "series", "provider_id": "epri-service-bus",
            "bus_source": "epri-production-models", "metric": "备用",
            "object_type": "grid", "names": ["北京电网"],
        })).structuredContent
        assert scoped["status"] == "ok", scoped["gaps"]
        assert scoped["data"]["next_actions"] == [{"tool": "search_bus_directory", "arguments": {
            "source": "epri-production-models", "kind": "metrics", "query": "备用"}}]
        assert "prepare_production_measurement_query" in scoped["data"]["workflow"]

    asyncio.run(run())


def test_prepare_national_grid_retries_with_grid_suffix():
    async def run():
        seen = []

        async def read(tool, args):
            seen.append((tool, args["object_name"]))
            if args["object_name"] == "浙江":
                return {"status": "ok", "data": {
                    "business_resolution": {"state": "needs_object_disambiguation"},
                    "next_actions": [],
                }}
            return {"status": "ok", "data": {
                "business_resolution": {"object": {"id": "0101330000"}, "state": "ready_for_binding_lookup"},
                "next_actions": [{"tool": "discover_national_measurements", "arguments": {
                    "method": "PwrgridConMeasure", "object_ids": ["0101330000"], "metric_id": "11032001",
                }}],
            }}

        plan = await DynamicSlice(read).prepare_national(
            "省网负荷", "grid", ["浙江"], "2026-06-15T00:00:00+08:00", "2026-06-15T01:00:00+08:00"
        )
        assert len(plan["reads"]) == 1
        assert plan["reads"][0]["object"] == "浙江"
        assert seen == [("discover_national_bus", "浙江"), ("discover_national_bus", "浙江电网")]

        metric_fail_calls = []

        async def read_metric_unresolved(tool, args):
            metric_fail_calls.append(args["object_name"])
            return {"status": "ok", "data": {
                "business_resolution": {"object": {"id": "0101330000"}, "state": "metric_definition_unresolved"},
                "next_actions": [],
            }}

        unresolved = await DynamicSlice(read_metric_unresolved).prepare_national(
            "未知指标", "grid", ["浙江"], "2026-06-15T00:00:00+08:00", "2026-06-15T01:00:00+08:00"
        )
        assert len(unresolved["issues"]) == 1
        assert metric_fail_calls == ["浙江"]

    asyncio.run(run())


def test_prepare_dynamic_slice_national_dictionary(tmp_path, monkeypatch):
    import json
    from pathlib import Path
    from data_gateway.server import create_server
    from data_gateway.service import Gateway

    root = Path(__file__).resolve().parents[1]
    paths = [str(p) for p in (root / "providers/epri-national-dispatch-bus/contracts").glob("*.json")]
    config = tmp_path / "gateway.json"
    token = tmp_path / "national.token"
    token.write_text("fixture-token")
    config.write_text(json.dumps({
        "toolset_sources": paths,
        "tool_connections": {"epri-national-dispatch-bus": {
            "url": "http://fixture", "token_file": str(token),
            "state_path": str(tmp_path / "state"), "source_fingerprint": "fixture",
        }},
    }))
    monkeypatch.setenv("DATA_GATEWAY_STATE_DIR", str(tmp_path / "gw-state"))
    monkeypatch.setenv("DATA_GATEWAY_ENABLE_DERIVED_PREVIEW", "1")
    server = create_server(Gateway.from_file(config))

    async def run():
        prov = (await server.call_tool("prepare_dynamic_slice", {
            "kind": "dictionary", "provider_id": "epri-national-dispatch-bus",
            "object_type": "grid", "province_only": True,
        })).structuredContent
        assert prov["status"] == "ok", prov["gaps"]
        read_args = prov["data"]["reads"][0]["arguments"]
        assert prov["data"]["reads"][0]["tool"] == "query_national_model_records"
        assert read_args["table"] == "SG_CON_PWRGRID_B"
        assert read_args["filters"] == {"LEVEL": "1003"}

        dc = (await server.call_tool("prepare_dynamic_slice", {
            "kind": "dictionary", "provider_id": "epri-national-dispatch-bus", "object_type": "dc",
        })).structuredContent
        assert dc["status"] == "ok", dc["gaps"]
        assert dc["data"]["reads"][0]["arguments"]["table"] == "SG_CON_HVDCSYS_B"

        bad = (await server.call_tool("prepare_dynamic_slice", {
            "kind": "dictionary", "provider_id": "epri-national-dispatch-bus",
            "object_type": "plant", "province_only": True,
        })).structuredContent
        assert bad["status"] == "error"

    asyncio.run(run())
