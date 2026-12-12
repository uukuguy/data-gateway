"""A missing result is only meaningful after a complete bounded read."""
import asyncio

import pytest

from data_gateway.semantic_slice_source import evaluate_national
from data_gateway.dynamic_slice import DynamicSlice

TABLE = "SG_CON_SUBSTATION_B"
START, END = "2026-06-01T00:00:00+08:00", "2026-06-01T01:00:00+08:00"


def jurisdiction(overrides, **kwargs):
    async def read(tool, args):
        stage = tool
        if tool == "query_national_model_records":
            stage = "station" if args["table"] == TABLE else "parent"
        if stage in overrides:
            return overrides[stage]
        if stage == "search_national_directory":
            return {"status": "ok", "data": {"rows": [{"PROPERTY_NAME_ENG": col}
                    for col in ("ID", "NAME", "PG_ID", "PARENT_ID", "REGION", "LEVEL")]}}
        if stage == "prepare_national_query":
            return {"status": "partial", "data": {"state": "queued", "job_id": "J"}}
        if stage == "advance_national_query":
            return {"status": "ok", "data": {"state": "succeeded"}}
        return {"status": "ok", "data": {"rows": []}}

    return asyncio.run(evaluate_national(read, TABLE, {"substation_name": "站"}, **kwargs))[1]


FAIL = {"status": "error", "gaps": [{"reason": "source_timeout", "message": "private"}],
        "provenance": {"request_id": "r1"}}


@pytest.mark.parametrize("stage", ["station", "search_national_directory", "read_national_result"])
def test_child_failure_preserves_reason(stage):
    data = jurisdiction({stage: FAIL})
    assert data["status"] == "error" and data["request_id"] == "r1"
    assert data["reason"] == "source_timeout" and "private" not in str(data)


def test_no_false_absence_or_drift():
    assert jurisdiction({})["status"] == "not_found"
    assert jurisdiction({}, published=set())["status"] == "unavailable"
    assert jurisdiction({"search_national_directory": FAIL}, previous_binding={"fingerprint": "old"})["status"] == "error"
    for stage, data in [("station", {"next_page": 2}), ("advance_national_query", {"state": "paused"}),
                        ("read_national_result", {"next_cursor": "more"}), ("station", {"partial": True})]:
        assert jurisdiction({stage: {"status": "ok", "data": {"rows": [], **data}}})["status"] == "partial"


def test_parent_timeout_preserves_verified_station():
    data = jurisdiction({"station": {"status": "ok", "data": {"rows": [
        {"ID": "1", "NAME": "站", "PG_ID": "2", "REGION": "河北省"}]}}, "parent": FAIL})
    assert data["status"] == "partial" and data["substation"]["ID"] == "1"
    assert data["admin_province"] == "河北省" and data["dispatch_provincial_grid"] is None
    assert data["unresolved"] == ["dispatch_provincial_grid"] and data["reason"] == "source_timeout"


def test_metric_continuation_cannot_auto_bind():
    async def read(tool, args):
        if tool == "find_business_objects":
            return {"status": "ok", "data": {"objects": [{"object_ref": {"id": "x"}}]}}
        return {"status": "ok", "data": {"metrics": [{"query_options": [{"metric_ref": {"id": "m"}}]}],
                                         "next_offset": 50}}
    plan = asyncio.run(DynamicSlice(read).prepare("series", "m", "grid", ["a"], START, END))
    assert plan["reads"][0]["requires_choice"] is True
    assert plan["issues"][0]["next_page"]["arguments"]["offset"] == 50


@pytest.mark.parametrize("ids, selector, stage", [([None], False, "read"), ([None], True, "source_unresolved"),
                                                  (["a", "b"], True, "choose_source"), ([], True, "empty_window")])
def test_no_selector_differs_from_null_column(ids, selector, stage):
    async def read(tool, args):
        if tool == "discover_metric_sources":
            return {"status": "ok", "data": {"sources": [{"source_id": key} for key in ids],
                                             "has_source_column": selector}}
        assert stage == "read" and args["source_id"] is None
        return {"status": "ok", "data": {"stage": "read"}}
    data = asyncio.run(DynamicSlice(read).series_page({}, START, END, None))["data"]
    assert data["stage"] == stage
    if not ids:
        assert data["next_page"]["arguments"]["start_time"].startswith("2026-06-01T00:30")


@pytest.mark.parametrize("page", [{"next_offset": 1}, {"truncated": True}])
def test_provincial_reader_never_pins_first_page(monkeypatch, page):
    from types import SimpleNamespace
    from data_gateway import slice_bindings

    async def discover(get_runtime, name, arguments):
        assert name == "discover_metric_sources"
        return {"status": "ok", "data": {"sources": [{"source_id": "a"}], **page}}

    monkeypatch.setattr(slice_bindings, "invoke_registered", discover)
    runtime = SimpleNamespace(published={"discover_metric_sources", "query_object_series"})
    readers = slice_bindings.bind_readers(gateway=None, get_runtime=lambda: runtime, page_store=None,
                                         slice_source_revision=lambda tool: "v1", dynamic_read=None)
    args = {"metric_ref": {}, "source_id": None}
    preferred = asyncio.run(readers[3](args, START, END, ["a"]))
    paged = asyncio.run(readers[4]({}, "id", args, {}, START, END, 30, None))
    for response in (preferred, paged):
        assert response.structuredContent["status"] == "partial"
        assert response.structuredContent["gaps"][0]["reason"] == "source_candidates_incomplete"


def test_legacy_view_requires_full_original_digest_and_binding():
    from types import SimpleNamespace
    from data_gateway.progressive_discovery import fingerprint
    from data_gateway.slice_bindings import source_revision_reader

    tool = "query_source_records"
    connections = {"unrelated": {"url": "fixture"}}
    settings = SimpleNamespace(tool_connections=connections)
    binding = {"generation": 16, "available": True}
    store = SimpleNamespace(capture=lambda: binding)
    gateway = SimpleNamespace(catalog=SimpleNamespace(settings=settings),
                              data_sources=SimpleNamespace(binding_store=store))
    definition = SimpleNamespace(input_schema={}, toolset_id="records",
                                 execution=SimpleNamespace(target="local/read"))
    registered = SimpleNamespace(definition=definition, contract={}, provider="grid",
                                 provider_metadata={"provider_id": "grid"})
    runtime = SimpleNamespace(tools={tool: registered})
    revision = source_revision_reader(gateway, lambda: runtime)
    old = fingerprint({"tool": tool, "schema": {}, "contract": {}, "binding": 16,
                       "provider": registered.provider_metadata, "connections": connections})
    new = revision(tool)
    assert old != new and old in revision(tool, include_legacy=True)
    stale = fingerprint({"tool": tool, "schema": {}, "contract": {}, "binding": 16,
                         "provider": registered.provider_metadata, "connections": {}})
    assert stale not in revision(tool, include_legacy=True)
    connections["unrelated"]["url"] = "changed"
    assert revision(tool) == new and old not in revision(tool, include_legacy=True)
    connections["unrelated"]["url"] = "fixture"
    binding["generation"] += 1
    assert not {old, new}.intersection(revision(tool, include_legacy=True))
