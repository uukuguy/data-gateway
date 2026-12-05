import asyncio

import pytest

from data_gateway.derived_trial import preview_source_slice


@pytest.mark.parametrize(("tool", "size_key"), [
    ("query_source_records", "limit"),
    ("query_national_model_records", "page_size"),
    ("query_bus_model_records", "page_size"),
])
def test_preview_reads_source_without_semantic_registry(tool, size_key):
    async def read(tool, arguments):
        return {"tool": tool, "arguments": arguments}

    result = asyncio.run(preview_source_slice(
        read, tool, {"table": "generation", "columns": ["power"]}
    ))
    assert result["tool"] == tool
    assert result["arguments"][size_key] == 20


def test_preview_rejects_unsupported_tools_and_unbounded_pages():
    async def read(*args):
        pytest.fail("Invalid preview must not reach a provider")

    for tool, arguments in [
        ("execute_sql", {}),
        ("query_source_records", {"limit": 1000}),
        ("query_national_model_records", {"page_index": 2}),
    ]:
        with pytest.raises(ValueError):
            asyncio.run(preview_source_slice(read, tool, arguments))


def test_preview_is_discoverable_and_respects_source_publication(tmp_path, monkeypatch):
    from data_gateway.server import create_server
    from data_gateway.service import Gateway

    config = tmp_path / "config.json"
    config.write_text('{"limits": {"cache_path": null}}')
    monkeypatch.setenv("DATA_GATEWAY_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DATA_GATEWAY_ENABLE_DERIVED_PREVIEW", "1")
    server = create_server(Gateway.from_file(config))

    async def run():
        names = {tool.name for tool in await server.list_tools()}
        from data_gateway.progressive_discovery import encode_request
        from data_gateway.derived_trial import SLICE_TOOL_NAMES

        assert SLICE_TOOL_NAMES <= names
        schema = next(t.inputSchema for t in await server.list_tools() if t.name == "prepare_slice_view")
        assert {tuple(mode["required"]) for mode in schema["anyOf"]} == {("query",), ("table",), ("draft_ref",)}
        missing = await server.call_tool("prepare_slice_view", {})
        assert missing.structuredContent["gaps"][0]["reason"] == "invalid_slice_query"

        discovered = await server.call_tool("discover_gateway", {})
        assert all(name in discovered.structuredContent["data"]["runtime"]["slice_views"]
                   for name in SLICE_TOOL_NAMES)
        uri = "gateway://discovery/v1/catalog/" + encode_request({"view": "tools", "limit": 20})
        import json
        packet = json.loads((await server.read_resource(uri))[0].content)
        assert all(name in packet["slice_views"] for name in SLICE_TOOL_NAMES)
        usage = await server.call_tool("describe_gateway_contract", {
            "tool_name": "prepare_slice_view", "section": "usage",
        })
        guide = usage.structuredContent["data"]["usage"]
        assert guide["guide"]["version"] == "slice-view-construction/1"
        assert "discuss" in guide["stages"]
        assert "national_tasks" not in guide["shapes"]
        assert "query_national_model_records" not in names
        response = await server.call_tool("preview_derived_source", {
            "tool": "query_national_model_records",
            "arguments": {"columns": ["name"]},
        })
        assert response.structuredContent["status"] == "error"
        assert response.structuredContent["gaps"][0]["reason"] == "invalid_source_preview"

    asyncio.run(run())


def test_slice_statistics_preserve_zero_and_count_missing():
    from data_gateway.derived_trial import summarize_slice

    stats = summarize_slice([{"power": "1.25"}, {"power": 0}, {}, {"power": "bad"}], ["power"])
    assert stats["power"] == {
        "valid": 2, "missing": 1, "invalid": 1,
        "sum": "1.25", "min": "0", "max": "1.25", "mean": "0.625",
    }


def test_slice_view_survives_store_reopen(tmp_path):
    from data_gateway.derived_trial import SliceViews

    store = SliceViews(tmp_path)
    definition = {"tool": "query_source_records", "arguments": {
        "table": "stations", "columns": ["name"], "filters": {"kind": "pumped"}
    }, "statistics": None}
    ref = store.save(definition)
    reopened = SliceViews(tmp_path)
    assert reopened.load(ref) == definition
    with pytest.raises(ValueError):
        reopened.load("../outside")


def test_sqlite_slice_can_be_saved_and_called_after_restart(tmp_path, monkeypatch):
    import json
    import sqlite3

    from data_gateway.server import create_server
    from data_gateway.service import Gateway
    from tests.binding_fixture import write_saved_binding

    with sqlite3.connect(tmp_path / "data.sqlite") as connection:
        connection.executescript("""
            CREATE TABLE stations (id INTEGER PRIMARY KEY, name TEXT, observed_at TEXT);
            INSERT INTO stations VALUES (1, 'A', '2025-01-01'), (2, 'B', '2025-02-01');
        """)
    database = {"driver": "sqlite", "source_id": "fixture",
                "data_path": "data.sqlite", "schemas": ["main"]}
    write_saved_binding(tmp_path, database)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"data_backend": "database", "database": database}))
    monkeypatch.setenv("DATA_GATEWAY_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DATA_GATEWAY_ENABLE_DERIVED_PREVIEW", "1")

    async def run():
        server = create_server(Gateway.from_file(config))
        candidates = await server.call_tool("prepare_slice_view", {"query": "stations"})
        choose = candidates.structuredContent["data"]["next_actions"][0]
        fields = await server.call_tool(choose["tool"], choose["arguments"])
        continuation = fields.structuredContent["data"]["continuation"]
        temporary = fields.structuredContent["data"]["dynamic_analysis"]
        created = await server.call_tool(temporary["tool"], {**temporary["arguments"],
            "columns": ["name"], "filters": {"name": "B"}})
        actions = created.structuredContent["data"]["actions"]
        count = await server.call_tool(actions["count"]["tool"], actions["count"]["arguments"])
        assert count.structuredContent["data"]["rows"] == [{"row_count": 1}]
        page = await server.call_tool(actions["read"]["tool"], actions["read"]["arguments"])
        assert page.structuredContent["data"]["rows"] == [{"name": "B"}]
        assert (await server.call_tool("list_slice_views", {})).structuredContent["data"]["views"] == []
        reuse = created.structuredContent["data"]["prepare_reuse"]
        verified_reuse = await server.call_tool(reuse["tool"], reuse["arguments"])
        persist = verified_reuse.structuredContent["data"]["next_action"]
        saved_reuse = await server.call_tool(persist["tool"], persist["arguments"])
        assert saved_reuse.structuredContent["data"]["slice_view_id"]
        prepared = await server.call_tool(continuation["tool"], {
            **continuation["arguments"], "columns": ["name"],
        })
        explore = prepared.structuredContent["data"]["explore_action"]
        explored = await server.call_tool(explore["tool"], explore["arguments"])
        assert explored.structuredContent["data"]["profile"]["columns"]["name"]["distinct_count"] == 2
        save = prepared.structuredContent["data"]["next_action"]
        checked = await server.call_tool(save["tool"], {**save["arguments"], "filter_parameters": {"name": "string"}})
        authorization = checked.structuredContent["data"]["next_action"]
        response = await server.call_tool(authorization["tool"], authorization["arguments"])
        duplicate = await server.call_tool(authorization["tool"], authorization["arguments"])
        assert duplicate.structuredContent["data"]["slice_view_id"] == response.structuredContent["data"]["slice_view_id"]
        action = response.structuredContent["data"]["next_action"]
        restarted = create_server(Gateway.from_file(config))
        entry = response.structuredContent["data"]["analysis_entry"]
        detail = await restarted.call_tool(entry["tool"], entry["arguments"])
        aggregate = detail.structuredContent["data"]["analysis_actions"][0]
        counts = await restarted.call_tool(aggregate["tool"], aggregate["arguments"])
        assert counts.structuredContent["data"]["rows"] == [{"row_count": 2}]
        full = await restarted.call_tool(action["tool"], action["arguments"])
        assert full.structuredContent["data"]["rows"] == [{"name": "A"}, {"name": "B"}]
        filtered = await restarted.call_tool(action["tool"], {
            **action["arguments"], "parameters": {"name": "B"},
        })
        assert filtered.structuredContent["data"]["rows"] == [{"name": "B"}]
        bound = await restarted.call_tool("validate_slice_view", {
            "tool": "query_source_records",
            "arguments": {"table": "main.stations", "columns": ["name"]},
            "filter_parameters": {"id": "integer"},
            "sample_parameters": {"id": 1},
        })
        verified = bound.structuredContent["data"]
        assert verified["verification"]["sample_count"] == 1
        saved = await restarted.call_tool("save_slice_view", {"validation_ref": verified["validation_ref"]})
        view_id = saved.structuredContent["data"]["slice_view_id"]
        missing = await restarted.call_tool("run_slice_view", {"slice_view_id": view_id})
        assert missing.structuredContent["gaps"][0]["reason"] == "invalid_slice_parameters"
        other = await restarted.call_tool("run_slice_view", {
            "slice_view_id": view_id, "parameters": {"id": 2},
        })
        assert other.structuredContent["data"]["rows"] == [{"name": "B"}]
        page = await restarted.call_tool(action["tool"], {**action["arguments"], "page_size": 1})
        first = page.structuredContent["data"]
        assert first["rows"] == [{"name": "A"}]
        next_page = first["next_page"]
        invalid_page = await restarted.call_tool(next_page["tool"], {
            **next_page["arguments"], "parameters": {"name": "B"},
        })
        assert invalid_page.structuredContent["gaps"][0]["reason"] == "invalid_slice_page"
        second = await restarted.call_tool(next_page["tool"], next_page["arguments"])
        assert second.structuredContent["data"]["rows"] == [{"name": "B"}]
        timed = await restarted.call_tool("save_slice_view", {
            "tool": "query_source_records",
            "arguments": {"table": "main.stations", "columns": ["name"]},
            "time_column": "observed_at", "start_time": "2025-01-01", "end_time": "2025-02-01",
        })
        timed_args = timed.structuredContent["data"]["next_action"]["arguments"]
        assert set(timed_args) == {"slice_view_id", "start_time", "end_time"}
        listed = await restarted.call_tool("list_slice_views", {"query": "stations"})
        views = listed.structuredContent["data"]["views"]
        saved_window = next(view for view in views if view["slice_view_id"] == timed_args["slice_view_id"])
        assert saved_window["required_parameters"] == ["start_time", "end_time"]
        assert "call" not in saved_window
        detail = saved_window["detail"]
        described = await restarted.call_tool(detail["tool"], detail["arguments"])
        assert described.structuredContent["data"]["call"]["arguments"] == timed_args
        empty = await restarted.call_tool("validate_slice_view", {"tool": "query_source_records",
            "arguments": {"table": "main.stations", "columns": ["name"], "filters": {"name": "missing"}}})
        assert empty.structuredContent["gaps"][0]["reason"] == "slice_sample_unverified"
        january = await restarted.call_tool("run_slice_view", timed_args)
        february = await restarted.call_tool("run_slice_view", {
            **timed_args, "start_time": "2025-02-01", "end_time": "2025-03-01",
        })
        assert january.structuredContent["data"]["rows"] == [{"name": "A"}]
        assert february.structuredContent["data"]["rows"] == [{"name": "B"}]

    asyncio.run(run())


def test_saved_time_window_is_bound_per_call():
    from data_gateway.derived_trial import bind_slice_window

    arguments = {"filters": {"station": "A"}}
    first = bind_slice_window(arguments, "observed_at", "2025-01-01", "2025-01-02")
    second = bind_slice_window(arguments, "observed_at", "2025-02-01", "2025-02-02")
    assert first["filters"]["observed_at"]["value"] == ["2025-01-01", "2025-01-02"]
    assert second["filters"]["observed_at"]["value"] == ["2025-02-01", "2025-02-02"]
    assert arguments == {"filters": {"station": "A"}}
    with pytest.raises(ValueError):
        bind_slice_window(arguments, "observed_at", "2025-02-02", "2025-02-01")


@pytest.mark.parametrize(("label", "code"), [("抽水蓄能", "1006"), ("电化学储能", "1011")])
def test_classification_candidate_follows_source_declared_mapping(label, code):
    from data_gateway.derived_trial import explore_dictionary_classifications

    async def source(table, columns, filters=None):
        if table.endswith("SG_DIC_EXAMPLE"):
            assert filters == {"LABEL": label}
            return [{"KEY": code, "LABEL": label}]
        assert filters == {"DIC_TABLE_NAME": "SG_DIC_EXAMPLE"}
        return [{"TABLE_NAME": "OBJECTS", "PROPERTY_NAME": "OBJECT_TYPE",
                 "DIC_CODE": "KEY", "DIC_NAME": "LABEL"}]

    candidates = asyncio.run(explore_dictionary_classifications("TEST.SG_DIC_EXAMPLE", label, source))
    assert candidates[0]["table_ref"] == "TEST.OBJECTS"
    assert candidates[0]["filters"] == {"OBJECT_TYPE": code}


def test_metric_slice_preserves_distinct_definitions_and_explicit_source_selection():
    from data_gateway.derived_trial import prepare_metric_slice

    async def source(tool, args):
        if tool == "list_object_metrics":
            return {"status": "ok", "data": {"metrics": [
                {"name": "功率", "definition": "实测", "query_options": [{"metric_ref": {"id": "observed"}}]},
                {"name": "功率", "definition": "预测", "query_options": [{"metric_ref": {"id": "forecast"}}]},
            ]}}
        if tool == "discover_metric_sources":
            return {"status": "ok", "data": {"sources": [{"source_id": None}]}}
        assert tool == "query_object_series"
        assert args["metric_ref"]["id"] == "forecast"
        return {"status": "ok", "data": {"points": [{"value": 1}]}}

    params = dict(object_type=None, object_name=None, object_ref={"object_id": "A"},
                  metric_query="功率", metric_ref=None, start_time="2025-01-01T00:00:00+08:00",
                  end_time="2025-01-02T00:00:00+08:00", offset=0)

    async def run():
        metrics = await prepare_metric_slice(source, dict, **params)
        assert [item["definition"] for item in metrics["data"]["metrics"]] == ["实测", "预测"]
        sources = await prepare_metric_slice(source, dict, **(params | metrics["data"]["next_actions"][1]))
        preview = await prepare_metric_slice(source, dict, **(params | sources["data"]["next_actions"][0]))
        assert preview["data"]["next_action"]["tool"] == "validate_slice_view"

    asyncio.run(run())


def test_value_profile_separates_codes_nulls_and_numeric_quantiles():
    from data_gateway.derived_trial import profile_slice_values

    rows = [
        {"type": "1006", "power": 0}, {"type": "1006", "power": "10"},
        {"type": "1011", "power": "20"}, {"type": None, "power": None},
    ]
    profile = profile_slice_values(rows, ["type", "power"], numeric_columns={"power"})
    assert profile["type"]["top_values"][0] == {"value": "1006", "count": 2}
    assert profile["type"]["null_count"] == 1
    assert "quantiles" not in profile["type"]
    assert profile["power"]["quantiles"]["p50"] == "10"


def test_national_slice_preserves_contract_and_window():
    from data_gateway.derived_trial import prepare_national_slice

    calls = []

    async def read(name, arguments):
        calls.append((name, arguments))
        return {"status": "ok", "data": {"next_actions": []}}

    query = dict(query="有功功率", object_type="generator", object_name="机组甲",
                 start_time="2024-01-01T00:00:00+08:00", end_time="2024-01-02T00:00:00+08:00")
    asyncio.run(prepare_national_slice(read, **query))
    name, params = calls[0]
    assert name == "discover_national_bus"
    assert params["object_type"] == "发电机"
    assert params["start_time"] == query["start_time"]
    assert params["end_time"] == query["end_time"]


def test_national_bound_view_uses_new_window_and_rejects_seconds():
    from data_gateway.derived_trial import national_measurement_arguments

    binding = {"method": "source-method", "object_ids": ["A"], "metric_id": "M",
               "data_source_id": "source"}
    window = ("2024-02-01T00:00:00+08:00", "2024-02-02T00:00:00+08:00")
    assert national_measurement_arguments(binding, *window) == {
        **binding, "start_time": window[0], "end_time": window[1],
    }
    with pytest.raises(ValueError, match="minute-aligned"):
        national_measurement_arguments(binding, "2024-02-01T00:00:01+08:00", window[1])


def test_national_record_view_converts_window_to_source_local_literals():
    from data_gateway.derived_trial import national_record_arguments

    args = {"table": "RECORDS", "columns": ["DATE_TIME"],
            "filters": [{"field": "ID", "op": "eq", "value": "A"}]}
    request = national_record_arguments(args, "DATE_TIME", "2024-01-01T16:00:00Z", "2024-01-02T01:00:00+08:00")
    assert request["filters"] == [
        *args["filters"],
        {"field": "DATE_TIME", "op": "gte", "value": "2024-01-02 00:00:00"},
        {"field": "DATE_TIME", "op": "lt", "value": "2024-01-02 01:00:00"},
    ]


def test_repeat_view_definition_returns_same_id_for_new_sample_window(tmp_path):
    from data_gateway.derived_trial import SliceViews

    store = SliceViews(tmp_path)
    definition = {"tool": "query_source_records", "arguments": {"table": "example", "columns": ["id"]}}
    assert store.save(definition) == store.save({**definition, "name": "alias",
                                                "sample_window": {"start_time": "another"}})
    assert len(list(store.list())) == 1


def test_provincial_metric_binding_reuses_mapping_without_reusing_object():
    from data_gateway.derived_trial import bind_provincial_metric

    metric = {"object_ref": {"source_instance": "snapshot", "object_type": "grid", "object_id": "beijing"},
              "measurement_id": "11032001", "measurement_object_type": "grid",
              "mapping_id": "minute", "revision": "r1"}
    jiangsu = {**metric["object_ref"], "object_id": "jiangsu"}
    rebound = bind_provincial_metric(metric, jiangsu, {"LEVEL": 1003})
    assert rebound == {**metric, "object_ref": jiangsu}
    assert metric["object_ref"]["object_id"] == "beijing"
    with pytest.raises(ValueError):
        bind_provincial_metric(metric, jiangsu, {"LEVEL": 1008})
    with pytest.raises(ValueError):
        bind_provincial_metric(metric, {**jiangsu, "source_instance": "other"}, {"LEVEL": 1003})


def test_source_preferences_only_select_explicitly_approved_available_sources():
    from data_gateway.derived_trial import choose_preferred_slice_source

    available = [{"source_id": "other"}, {"source_id": "shared"}]
    assert choose_preferred_slice_source(["province", "shared"], available) == "shared"
    assert choose_preferred_slice_source(["shared", "other"], available) == "shared"
    assert choose_preferred_slice_source(["missing"], available) is None
    with pytest.raises(ValueError):
        choose_preferred_slice_source(["shared", "shared"], available)


def test_time_page_windows_are_half_open_and_preserve_total_bound():
    from data_gateway.derived_trial import slice_time_page

    start, end = "2024-06-01T00:00:00+08:00", "2024-06-01T00:03:00+08:00"
    first, next_start = slice_time_page(start, end, 2)
    second, exhausted = slice_time_page(next_start, end, 2)
    assert first["start_time"] == start and first["end_time"] == second["start_time"]
    assert second["end_time"] == end and exhausted is None
    with pytest.raises(ValueError):
        slice_time_page(start, end, 61)


def test_national_province_binding_uses_only_registered_scope_and_source():
    from data_gateway.derived_trial import bind_national_province

    definition = {"method": "PwrgridConMeasure", "sample_minutes": 1,
                  "province_bindings": {"北京": {"object_id": "bj", "metric_id": "m1", "data_source_id": "s1"},
                                        "江苏": {"object_id": "js", "metric_id": "m2", "data_source_id": "s2"}}}
    assert bind_national_province(definition, "江苏") == {
        "method": "PwrgridConMeasure", "sample_minutes": 1, "object_ids": ["js"],
        "metric_id": "m2", "data_source_id": "s2"}
    with pytest.raises(ValueError):
        bind_national_province(definition, "未知省网")


def test_national_provincial_view_prepares_distinct_native_jobs(tmp_path, monkeypatch):
    import json
    from pathlib import Path

    from data_gateway.contracts import result
    from data_gateway.server import create_server
    from data_gateway.service import Gateway
    from data_gateway.toolset_runtime import ToolsetRuntime
    from data_gateway.toolset_runtime import as_result

    provider = Path(__file__).resolve().parents[1] / "providers/epri-national-dispatch-bus"
    config = tmp_path / "gateway.json"
    config.write_text(json.dumps({
        "toolset_sources": [str(path) for path in (provider / "contracts").glob("*.json")],
        "tool_connections": {"epri-national-dispatch-bus": {
            "url": "http://fixture", "token_file": str(tmp_path / "token"),
            "state_path": str(tmp_path / "provider"), "source_fingerprint": "fixture"}},
    }))
    monkeypatch.setenv("DATA_GATEWAY_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DATA_GATEWAY_ENABLE_DERIVED_PREVIEW", "1")
    calls = []

    async def source(runtime, name, params):
        calls.append((name, params))
        data = {"job_id": "sample"}
        if name == "read_national_measurements":
            data["points"] = [{"value": 1}]
        return as_result(result("ok", data))

    monkeypatch.setattr(ToolsetRuntime, "call", source)
    server = create_server(Gateway.from_file(config))
    window = {"start_time": "2024-06-01T00:00:00+08:00", "end_time": "2024-06-01T00:03:00+08:00"}
    bindings = {"北京": {"object_id": "bj", "metric_id": "m1", "data_source_id": "s1"},
                "江苏": {"object_id": "js", "metric_id": "m2", "data_source_id": "s2"}}

    async def call(name, args):
        return (await server.call_tool(name, args)).structuredContent

    async def run():
        proposed = await call("prepare_slice_view", {"query": "发受有功", "provider_id": "epri-national-dispatch-bus",
            "national_province_bindings": bindings, "sample_province": "北京", **window})
        assert calls == []
        action = proposed["data"]["next_action"]
        checked = await call(action["tool"], action["arguments"])
        action = checked["data"]["next_action"]
        saved = await call(action["tool"], action["arguments"])
        view = {"slice_view_id": saved["data"]["slice_view_id"]}
        assert calls[0][1]["object_ids"] == ["bj"]
        detail = (await call("describe_slice_view", view))["data"]
        assert detail["call_schema"]["properties"]["parameters"]["properties"]["province"]["enum"] == ["北京", "江苏"]
        for name, binding in bindings.items():
            response = await call("run_slice_view", {**view, **window, "parameters": {"province": name}})
            next_action = response["data"]["next_action"]
            assert next_action["tool"] == "prepare_national_measurement_query"
            assert next_action["arguments"]["object_ids"] == [binding["object_id"]]
            assert next_action["arguments"]["metric_id"] == binding["metric_id"]
            assert next_action["arguments"]["data_source_id"] == binding["data_source_id"]
        missing = await call("run_slice_view", {**view, **window, "parameters": {"province": "河北"}})
        assert missing["gaps"][0]["reason"] == "national_province_binding_missing"
        assert len(calls) == 3
        planned = await call("prepare_dynamic_slice", {"kind": "records",
            "provider_id": "epri-national-dispatch-bus", "table": "PLANT_B",
            "model_domain": "generation", "columns": ["ID", "TYPE"], "filters": {"AREA": "03"}})
        assert len(calls) == 3
        actions = planned["data"]["actions"]
        aggregate = await call(actions["count"]["tool"], {**actions["count"]["arguments"], "group_by": "TYPE"})
        assert calls[-1][0] == "prepare_national_query"
        assert aggregate["data"]["next_action"]["arguments"] == {"job_id": "sample"}
        await call(actions["read"]["tool"], actions["read"]["arguments"])
        assert calls[-1] == ("query_national_model_records", {"table": "PLANT_B",
            "columns": ["ID", "TYPE"], "domain": "generation", "filters": {"AREA": "03"},
            "page_index": 1, "page_size": 200})

    asyncio.run(run())


def test_view_window_contract_distinguishes_source_local_and_offset_forms():
    from jsonschema import Draft202012Validator

    from data_gateway.derived_trial import slice_window_contract

    bounds = {"start_time": "2024-01-01T00:00:00+08:00", "end_time": "2024-01-01T01:00:00Z"}
    contract = slice_window_contract("fixture", {"tool": "query_object_series"})
    validator = Draft202012Validator(contract["window_schema"])
    assert validator.is_valid(bounds)
    for field in bounds:
        assert not validator.is_valid({**bounds, field: "2024-01-01T00:00:00"})
    assert contract["continuation_schema"] is None
    record = slice_window_contract("fixture", {"tool": "query_source_records", "time_column": "DATE"})
    assert Draft202012Validator(record["window_schema"]).is_valid(
        {"start_time": "2024-01-01", "end_time": "2024-01-02"})
    continuation = Draft202012Validator(record["continuation_schema"])
    assert continuation.is_valid({"slice_view_id": "fixture", "page_ref": "0" * 32})
    assert not continuation.is_valid({"slice_view_id": "fixture", "page_ref": "0" * 32, **bounds})


@pytest.mark.parametrize("strategy", ["values", "key_ranges", "text_key_ranges"])
def test_scan_limited_saved_view_offers_executable_partitions(tmp_path, monkeypatch, strategy):
    import json
    import sqlite3

    from data_gateway.derived_trial import SliceViews
    from data_gateway.server import create_server
    from data_gateway.service import Gateway
    from tests.binding_fixture import write_saved_binding

    text_keys = strategy == "text_key_ranges"
    key_type = "TEXT" if text_keys else "INTEGER"
    key_expression = "printf('%04d', id)" if text_keys else "id"
    with sqlite3.connect(tmp_path / "data.sqlite") as connection:
        connection.executescript(f"""
            CREATE TABLE inventory (id {key_type} PRIMARY KEY, grid TEXT);
            CREATE INDEX inventory_grid ON inventory(grid);
            WITH RECURSIVE ids(id) AS (
                VALUES (1) UNION ALL SELECT id + 1 FROM ids WHERE id < 102
            )
            INSERT INTO inventory SELECT {key_expression}, CASE id % 3
                WHEN 0 THEN NULL WHEN 1 THEN 'north' ELSE 'south' END FROM ids;
        """)
    database = {"driver": "sqlite", "source_id": "fixture",
                "data_path": "data.sqlite", "schemas": ["main"]}
    write_saved_binding(tmp_path, database)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"data_backend": "database", "database": database}))
    state = tmp_path / "state"
    monkeypatch.setenv("DATA_GATEWAY_STATE_DIR", str(state))
    monkeypatch.setenv("DATA_GATEWAY_ENABLE_DERIVED_PREVIEW", "1")
    view_id = SliceViews(state / "slice-views").save({
        "name": "inventory", "tool": "query_source_records", "statistics": None,
        "arguments": {"table": "main.inventory", "columns": ["id", "grid"], "order_by": ["id"],
                      "filters": {"id": {"op": "gte", "value": "0002"}} if text_keys else {}},
    })

    from data_gateway.contracts import result
    from data_gateway.toolset_runtime import ToolsetRuntime

    original_call = ToolsetRuntime.call

    async def call(runtime, name, arguments, **options):
        if name == "prepare_data_query":
            filters = arguments["request"]["filters"]
            bounded = any(item["op"] == "range" for item in filters)
            if not filters or (strategy != "values" and not bounded):
                return result("ok", {"scan_risk": "high", "next_actions": [],
                                     "tables": [{"primary_key": ["id"]}]})
        return await original_call(runtime, name, arguments, **options)

    monkeypatch.setattr(ToolsetRuntime, "call", call)

    async def run():
        server = create_server(Gateway.from_file(config))
        preview = await server.call_tool("prepare_slice_view", {
            "query": "inventory", "table": "main.inventory", "columns": ["id", "grid"],
        })
        data = preview.structuredContent["data"]
        assert data["stage"] == "continue_source_read"
        fallback = data["next_actions"][0]
        assert fallback["tool"] == "query_source_records"
        assert fallback["arguments"]["order_by"] == ["id"]
        assert fallback["arguments"]["limit"] == 1000
        rows = await server.call_tool(fallback["tool"], fallback["arguments"])
        assert len(rows.structuredContent["data"]["rows"]) == 102
        first = await server.call_tool(fallback["tool"], {**fallback["arguments"], "limit": 10})
        next_page = first.structuredContent["data"]["next_page"]
        assert next_page["arguments"] == {**fallback["arguments"], "limit": 10, "offset": 10}
        second = await server.call_tool(next_page["tool"], next_page["arguments"])
        assert first.structuredContent["data"]["rows"][-1]["id"] < second.structuredContent["data"]["rows"][0]["id"]
        response = await server.call_tool("run_slice_view", {"slice_view_id": view_id, "page_size": 10})
        packet = response.structuredContent
        assert packet["gaps"][0]["reason"] == "slice_scan_risk"
        assert packet["status"] == "partial"
        plan = packet["data"]["partition_plan"]
        assert plan["strategy"] == ("key_ranges" if text_keys else strategy)
        assert plan["coverage"] == "complete"
        if strategy == "values":
            assert plan["field"] == "grid"
            assert {item["value"]: item["row_count"] for item in plan["partitions"]} == {
                None: 34, "north": 34, "south": 34,
            }
        else:
            assert plan["field"] == "id"
        actions = packet["data"]["next_actions"]
        partition_actions = [action for action in actions if action["tool"] == "run_slice_view"]
        assert partition_actions
        action = partition_actions[0]
        assert action["arguments"]["slice_view_id"] == view_id
        first = (await server.call_tool(action["tool"], action["arguments"])).structuredContent
        assert first["status"] == "ok"
        all_ids = []
        for partition in plan["partitions"]:
            current = partition["action"]
            ids = []
            while current is not None:
                page = (await server.call_tool(current["tool"], current["arguments"])).structuredContent
                assert page["status"] == "ok"
                if strategy == "values":
                    assert all(row["grid"] == partition["value"] for row in page["data"]["rows"])
                ids.extend(row["id"] for row in page["data"]["rows"])
                current = page["data"].get("next_page")
            if strategy == "values":
                assert len(ids) == partition["row_count"]
            else:
                low, high = partition["range"]
                assert len(ids) == partition["row_count"]
                assert all(low <= key < high for key in ids)
            all_ids.extend(ids)
        expected = [f"{number:04d}" for number in range(2, 103)] if text_keys else list(range(1, 103))
        assert sorted(all_ids) == expected

    asyncio.run(run())
