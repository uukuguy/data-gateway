import asyncio
from types import SimpleNamespace

import pytest

from data_gateway.controlled_read import ReadBinding, composed_read, dispatch_composed
from data_gateway.platform_execution import Limits, source_read
from data_gateway.provider_access import ProviderGrant, access_scope
from data_gateway.toolset_runtime import as_result


def fixture():
    calls = []
    held = []
    revision = "b" * 64

    @composed_read(ReadBinding("records", "source", revision))
    async def parent(read):
        held.append(read)
        return await read({"limit": 1})

    def tool(provider, handler):
        return SimpleNamespace(
            handler=handler,
            provider_metadata={"provider_id": provider},
            definition=SimpleNamespace(execution=SimpleNamespace(kind="local")),
            annotations=SimpleNamespace(
                readOnlyHint=True, destructiveHint=False, openWorldHint=False
            ),
        )

    async def records(limit):
        source_read()
        calls.append(limit)
        return {"status": "ok", "data": {"rows": ["one"]}}

    tools = {"parent": tool("app", parent), "records": tool("source", records)}

    async def call(name, arguments):
        return as_result(await tools[name].handler(**arguments))

    runtime = SimpleNamespace(
        tools=tools, max_seconds=10, published=set(tools), call=call
    )
    row = {
        "name": "records",
        "provider_id": "source",
        "tool_contract_revision": revision,
    }
    manager = SimpleNamespace(
        runtime=runtime, dispatch_snapshot=lambda: SimpleNamespace(entries={"x": row})
    )
    return manager, row, calls, held


def run(manager, **limits):
    return asyncio.run(
        dispatch_composed(
            manager, manager.runtime, "parent", {}, limits=Limits(**limits)
        )
    ).structuredContent


def test_read_scoped_and_not_reusable():
    manager, _, calls, held = fixture()
    assert run(manager)["data"]["rows"] == ["one"]
    with pytest.raises(RuntimeError):
        asyncio.run(held[0]({"limit": 2}))
    with pytest.raises(RuntimeError):
        asyncio.run(manager.runtime.call("parent", {}))
    assert calls == [1]


@pytest.mark.parametrize(
    "case", ["revision", "provider", "write", "nested", "hidden", "parent", "child"]
)
def test_refuse_before_source_read(case):
    manager, row, calls, _ = fixture()
    tools = manager.runtime.tools
    if case == "revision":
        row["tool_contract_revision"] = "a" * 64
    if case == "provider":
        row["provider_id"] = "different"
    if case == "write":
        tools["records"].annotations.readOnlyHint = False
    if case == "nested":
        tools["records"].handler = tools["parent"].handler
    if case == "hidden":
        manager.runtime.published.remove("records")
    providers = {"parent": {"source"}, "child": {"app"}}.get(case, {"source", "app"})
    with access_scope(ProviderGrant(frozenset(providers))):
        result = run(manager)
    assert result["status"] == "partial" and not calls
    assert result["data"]["complete"] is False


@pytest.mark.parametrize("key", ["children", "source_calls", "rows", "bytes"])
def test_parent_budget(key):
    manager, _, calls, _ = fixture()
    result = run(manager, **{key: 0})
    assert result["gaps"][0]["reason"] == f"platform_{key}_exhausted"
    assert calls == ([] if key in {"children", "source_calls"} else [1])


def test_publication_change_during_read():
    manager, _, calls, _ = fixture()

    async def invalidate(limit):
        manager.runtime = None
        calls.append(limit)
        return {"status": "ok"}

    manager.runtime.tools["records"].handler = invalidate
    result = run(manager)
    assert calls == [1] and result["gaps"][0]["reason"] == "publication_changed"


def test_reader_cannot_ignore_failed_transport():
    manager, _, calls, _ = fixture()
    original = manager.runtime.call

    async def error(name, args):
        if name == "records":
            calls.append(1)
            result = as_result({"status": "error"})
            result.isError = True
            return result
        return await original(name, args)

    manager.runtime.call = error
    assert run(manager)["gaps"][0]["reason"] == "source_read_failed"
    assert calls == [1]


def multi_fixture(change=lambda manager, row: None):
    from data_gateway.controlled_read import composed_reads
    from copy import copy

    manager, row, calls, held = fixture()
    runtime = manager.runtime
    runtime.tools["details"] = copy(runtime.tools["records"])
    runtime.tools["details"].provider_metadata = {"provider_id": "detail"}
    runtime.published.add("details")
    second = dict(row, name="details", provider_id="detail")
    manager.dispatch_snapshot = lambda: SimpleNamespace(entries={"a": row, "b": second})

    @composed_reads(
        first=ReadBinding("records", "source", row["tool_contract_revision"]),
        second=ReadBinding("details", "detail", second["tool_contract_revision"]),
    )
    async def parent(read):
        held.append(read)
        await read("first", {"limit": 1})
        change(manager, second)
        return await read("second", {"limit": 2})

    runtime.tools["parent"].handler = parent
    return manager, second, calls, held


def test_named_evidence_and_lifetime():
    from data_gateway.progressive_discovery import fingerprint

    manager, _, calls, held = multi_fixture()
    packet = run(manager)
    assert calls == [1, 2]
    steps = packet["provenance"]["controlled_reads"]
    assert [(s["step"], s["alias"], s["provider_id"]) for s in steps] == [
        (1, "first", "source"),
        (2, "second", "detail"),
    ]
    assert steps[0]["response_sha256"] == fingerprint(
        {"status": "ok", "data": {"rows": ["one"]}}
    )
    assert "rows" not in str(steps)
    with pytest.raises(RuntimeError):
        asyncio.run(held[0]("first", {"limit": 3}))


@pytest.mark.parametrize("case", ["grant", "revision", "provider", "hidden", "nested"])
def test_all_dependencies_checked_before_first_read(case):
    manager, row, calls, held = multi_fixture()
    runtime = manager.runtime
    if case == "revision":
        row["tool_contract_revision"] = "a" * 64
    if case == "provider":
        runtime.tools["details"].provider_metadata = {"provider_id": "other"}
    if case == "hidden":
        runtime.published.remove("details")
    if case == "nested":
        runtime.tools["details"].handler = runtime.tools["parent"].handler
    grant = ProviderGrant(frozenset({"app", "source"})) if case == "grant" else None
    with access_scope(grant):
        assert run(manager)["status"] == "partial"
    assert not calls and not held


@pytest.mark.parametrize("resource", ["children", "source_calls", "rows", "bytes"])
def test_cumulative_budget(resource):
    manager, _, calls, _ = multi_fixture()
    packet = run(manager, **{resource: 50 if resource == "bytes" else 1})
    assert packet["gaps"][0]["reason"] == f"platform_{resource}_exhausted"
    assert calls == ([1] if resource in {"children", "source_calls"} else [1, 2])
    assert "one" not in str(packet["data"])


@pytest.mark.parametrize("case", ["revision", "grant", "restart"])
def test_change_between_reads(case):
    def change(manager, row):
        if case == "revision":
            row["tool_contract_revision"] = "f" * 64
        elif case == "grant":
            manager.runtime.published.remove("details")
        else:
            manager.runtime = None

    manager, _, calls, _ = multi_fixture(change)
    assert run(manager)["status"] == "partial"
    assert calls == [1]


def test_partial_child_cannot_be_promoted_to_success():
    manager, _, _, _ = multi_fixture()

    async def incomplete(limit):
        return {"status": "partial", "data": {"rows": [], "cursor": "next"}}

    manager.runtime.tools["records"].handler = incomplete
    assert run(manager)["gaps"][0]["reason"] == "source_read_incomplete"


def test_rebuilt_gateway_checks_pins_and_parent_revision(tmp_path, monkeypatch):
    import json
    import sys

    from data_gateway.controlled_read import composed_reads
    from data_gateway.server import create_server
    from data_gateway.service import Gateway

    calls = []
    module = sys.modules[__name__]

    def inventory():
        calls.append("inventory")
        return {"status": "ok", "data": {"rows": ["synthetic"]}}

    monkeypatch.setattr(module, "inventory", inventory, raising=False)
    monkeypatch.setenv("DATA_GATEWAY_STATE_DIR", str(tmp_path))

    def directory():
        calls.append("directory")
        return {"status": "ok", "data": {"rows": ["D1"]}}

    monkeypatch.setattr(module, "directory", directory, raising=False)

    def build(version, pin=None):
        paths = []
        if pin:

            @composed_reads(
                lookup=ReadBinding("directory", "catalog", lookup_pin),
                items=ReadBinding("inventory", "fixture", pin),
            )
            async def report(read):
                await read("lookup", {})
                return await read("items", {})

            monkeypatch.setattr(module, "report", report, raising=False)
        for name, provider in [
            ("directory", "catalog"),
            ("inventory", "fixture"),
            ("report", "application"),
        ]:
            if name == "report" and not pin:
                continue
            manifest = {
                "contract_version": 1,
                "id": name,
                "title": name,
                "description": name,
                "provider": provider,
                "version": "1",
                "metadata": {"provider_id": provider},
                "tools": [
                    {
                        "name": name,
                        "description": name + (version if name == "inventory" else ""),
                        "input_schema": {
                            "type": "object",
                            "additionalProperties": False,
                        },
                        "output_schema": {"type": "object"},
                        "annotations": {
                            "readOnlyHint": True,
                            "destructiveHint": False,
                            "openWorldHint": False,
                        },
                        "environment_required": False,
                        "execution": {"kind": "local", "target": f"{__name__}:{name}"},
                    }
                ],
            }
            path = tmp_path / f"{name}.json"
            path.write_text(json.dumps(manifest))
            paths.append(str(path))
        config = tmp_path / "config.json"
        config.write_text(
            json.dumps({"toolset_sources": paths, "limits": {"cache_path": None}})
        )
        return create_server(Gateway.from_file(config))

    def revision(manager, name):
        return next(
            row["tool_contract_revision"]
            for row in manager.dispatch_snapshot().entries.values()
            if row["name"] == name
        )

    async def client_read(server):
        from mcp.shared.memory import create_connected_server_and_client_session

        async with create_connected_server_and_client_session(server) as client:
            assert {"directory", "inventory", "report"} <= {
                tool.name for tool in (await client.list_tools()).tools
            }
            return await client.call_tool("report", {})

    baseline = build("v1")._tool_manager
    lookup_pin = revision(baseline, "directory")
    pin = revision(baseline, "inventory")
    result = asyncio.run(client_read(build("v1", pin)))
    steps = result.structuredContent["provenance"]["controlled_reads"]
    assert [s["tool_contract_revision"] for s in steps] == [lookup_pin, pin]
    assert json.loads(result.content[0].text) == result.structuredContent
    stale = build("v2", pin)._tool_manager
    stopped = asyncio.run(stale.call_tool("report", {})).structuredContent
    assert stopped["gaps"][0]["reason"] == "source_contract_changed"
    assert calls == ["directory", "inventory"]
    updated = build("v2", revision(stale, "inventory"))._tool_manager
    assert revision(updated, "report") != revision(stale, "report")
    with access_scope(ProviderGrant(frozenset({"application", "catalog"}))):
        denied = asyncio.run(updated.call_tool("report", {})).structuredContent
    assert denied["gaps"][0]["reason"] == "source_not_authorized"
    assert calls == ["directory", "inventory"]
    assert (
        asyncio.run(updated.call_tool("report", {})).structuredContent["status"] == "ok"
    )


@pytest.mark.parametrize(
    "case,reason",
    [
        ("missing", "source_read_incomplete"),
        ("unknown", "invalid_read_dependency"),
        ("revoke", "publication_changed"),
        ("transport", "source_read_failed"),
    ],
)
def test_cannot_hide_missing_or_failed_step(case, reason):
    from data_gateway.controlled_read import composed_reads

    manager, _, calls, _ = multi_fixture()
    tool = manager.runtime.tools["parent"]

    @composed_reads(**tool.handler.controlled_reads)
    async def incomplete(read):
        await read("first", {"limit": 1})
        try:
            if case == "unknown":
                await read("records", {})
            if case == "revoke":
                with access_scope(ProviderGrant(frozenset({"app", "source"}))):
                    await read("second", {"limit": 2})
            if case == "transport":
                await read("second", {})
        except Exception:
            pass
        return {"status": "ok"}

    tool.handler = incomplete
    assert run(manager)["gaps"][0]["reason"] == reason
    assert calls == [1]


def test_partial_keeps_cursor_and_receipt():
    manager, _, _, _ = multi_fixture()

    async def partial(limit):
        return {
            "status": "partial",
            "data": {"cursor": "next"},
            "provenance": {"request_id": "r"},
        }

    manager.runtime.tools["details"].handler = partial
    packet = run(manager)
    assert packet["status"] == "partial"
    assert packet["data"]["cursor"] == "next"
    assert packet["provenance"]["request_id"] == "r"
    assert packet["provenance"]["controlled_reads"][1]["status"] == "partial"
