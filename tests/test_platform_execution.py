import asyncio
from types import SimpleNamespace

import pytest

from data_gateway.platform_execution import Limits, bind_source, dispatch, invoke_registered, source_read
from data_gateway.provider_access import ProviderGrant, access_scope
from data_gateway.toolset_runtime import as_result


def run(fn, *, limits=None, seconds=10):
    calls = []
    runtime = SimpleNamespace(max_seconds=seconds, published={"read"}, tools={
        "read": SimpleNamespace(provider_metadata={"provider_id": "p"})})
    active = [runtime]

    async def child(name, arguments):
        calls.append(name)
        source_read()
        return as_result({"status": "ok", "data": {"rows": [1, 2]}})

    runtime.call = child

    async def platform(name, arguments):
        return await fn(active, lambda: invoke_registered(lambda: active[0], "read", {}))

    response = asyncio.run(dispatch(SimpleNamespace(call_tool=platform), runtime,
                                    lambda: active[0], "view", {"offset": 17}, {}, limits=limits))
    return response.structuredContent, calls


@pytest.mark.parametrize("resource", ["rows", "bytes", "children", "source_calls"])
def test_stop_before_another_read(resource):
    async def read(active, child):
        await child()
        return await child()
    packet, calls = run(read, limits=Limits(**{resource: 0}))
    assert packet["status"] == "partial"
    assert packet["gaps"][0]["reason"] == f"platform_{resource}_exhausted"
    assert packet["data"]["unfinished_scope"] == {"offset": 17}
    assert len(calls) <= 1


def test_no_mixed_generation_or_new_authority():
    async def changed(active, child):
        await child()
        active[0] = SimpleNamespace()
        return await child()
    packet, calls = run(changed)
    assert calls == ["read"] and packet["gaps"][0]["reason"] == "publication_changed"
    with access_scope(ProviderGrant(frozenset({"other"}))):
        packet, calls = run(changed)
        assert not calls and packet["gaps"][0]["reason"] == "source_not_authorized"


def test_source_binding_and_deadline():
    async def changed(active, child):
        bind_source("db", 1)
        await child()
        bind_source("db", 2)
        return await child()
    packet, calls = run(changed)
    assert calls == ["read"] and packet["gaps"][0]["reason"] == "source_binding_changed"

    async def slow(active, child):
        await asyncio.sleep(0.1)
        return await child()
    packet, calls = run(slow, seconds=0.01)
    assert not calls and packet["gaps"][0]["reason"] == "query_timeout"


def test_dispatch_skips_dynamic_views_and_caches_by_grant(tmp_path, monkeypatch):
    from data_gateway.server import create_server
    from data_gateway.service import Gateway
    from data_gateway.slice_store import SliceViews

    config = tmp_path / "config.json"
    config.write_text('{"toolset_sources":[],"limits":{"cache_path":null}}')
    monkeypatch.setenv("DATA_GATEWAY_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("DATA_GATEWAY_ENABLE_DERIVED_PREVIEW", "1")
    manager = create_server(Gateway.from_file(config))._tool_manager
    shared = manager.dispatch_snapshot()
    assert manager.dispatch_snapshot() is shared
    with access_scope(ProviderGrant(frozenset({"p"}))):
        assert manager.dispatch_snapshot().access_view_id != shared.access_view_id
    with access_scope(ProviderGrant(frozenset({"q"}))):
        assert manager.dispatch_snapshot().access_view_id != shared.access_view_id
    scans = []
    original = SliceViews.list
    def counted(store):
        scans.append(1)
        yield from original(store)
    monkeypatch.setattr(SliceViews, "list", counted)
    manager.progressive_snapshot()
    manager.progressive_snapshot()
    assert scans == [1]
    SliceViews(tmp_path / "slice-views").save({"tool": "unpublished"})
    manager.dispatch_snapshot()
    assert scans == [1]
    manager.progressive_snapshot()
    assert scans == [1, 1]


def test_schema_cache_tracks_mutation():
    from data_gateway.toolset_runtime import validate_schema
    schema = {"type": "object", "properties": {"value": {"type": "string"}}}
    validate_schema(schema)
    schema["properties"]["value"] = {"$ref": "https://example.invalid/unsupported"}
    with pytest.raises(ValueError, match="self-contained"):
        validate_schema(schema)


def test_child_concurrency_is_bounded_and_ordered():
    from data_gateway.platform_execution import bounded_map
    active = peak = 0
    async def read(i):
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        await asyncio.sleep(0.001)
        active -= 1
        return i
    assert asyncio.run(bounded_map(list(range(12)), read)) == list(range(12))
    assert peak == 4


@pytest.mark.parametrize("retry", [False, True])
def test_live_grant_revoked_after_first_read(tmp_path, monkeypatch, retry):
    from data_gateway.http_middleware import BearerMiddleware

    grants = tmp_path / "grants.json"
    grants.write_text('{"reader":{"providers":["p"]}}')
    monkeypatch.setenv("DATA_GATEWAY_ACCESS_FILE", str(grants))
    calls = []

    async def read(name, arguments):
        calls.append(name)
        source_read()
        return as_result({"status": "ok", "data": {"rows": [1]}})

    runtime = SimpleNamespace(max_seconds=10, published={"read"}, call=read, tools={
        "read": SimpleNamespace(provider_metadata={"provider_id": "p"})})

    async def platform(name, arguments):
        first = await invoke_registered(lambda: runtime, "read", {})
        grants.write_text('{}')
        if retry:
            return await invoke_registered(lambda: runtime, "read", {})
        return first

    packets = []

    async def app(scope, receive, send):
        response = await dispatch(SimpleNamespace(call_tool=platform), runtime, lambda: runtime, "view", {}, {})
        packets.append(response.structuredContent)

    middleware = BearerMiddleware(app, "owner")
    scope = {"type": "http", "path": "/mcp", "headers": [(b"authorization", b"Bearer reader")]}
    asyncio.run(middleware(scope, None, None))
    packet, = packets
    assert calls == ["read"]
    assert packet["status"] == "partial"
    assert packet["gaps"][0]["reason"] == "authorization_view_changed"
    assert "rows" not in packet["data"]
    assert packet["data"]["usage"]["source_calls"] == 1
