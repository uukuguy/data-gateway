import asyncio
import json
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


@pytest.fixture
def published_reads(tmp_path, monkeypatch):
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

    def build(version, pin=None, *, single=False, unsafe=None):
        paths = []
        if pin:

            @composed_reads(
                lookup=ReadBinding("directory", "catalog", lookup_pin),
                items=ReadBinding("inventory", "fixture", pin),
            )
            async def report(read):
                await read("lookup", {})
                return await read("items", {})

            if single:

                @composed_read(ReadBinding("inventory", "fixture", pin))
                async def report(read):
                    return await read({})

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
            if unsafe == name:
                manifest["tools"][0]["annotations"]["openWorldHint"] = True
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

    baseline = build("v1")._tool_manager
    lookup_pin = revision(baseline, "directory")
    pin = revision(baseline, "inventory")
    return build, calls, revision, lookup_pin, pin


def test_rebuilt_gateway_checks_pins_and_parent_revision(published_reads):
    build, calls, revision, lookup_pin, pin = published_reads

    async def client_read(server):
        from mcp.shared.memory import create_connected_server_and_client_session

        async with create_connected_server_and_client_session(server) as client:
            assert {"directory", "inventory", "report"} <= {
                tool.name for tool in (await client.list_tools()).tools
            }
            return await client.call_tool("report", {})

    result = asyncio.run(client_read(build("v1", pin)))
    steps = result.structuredContent["provenance"]["controlled_reads"]
    assert [s["tool_contract_revision"] for s in steps] == [lookup_pin, pin]
    assert json.loads(result.content[0].text) == result.structuredContent
    stale = build("v2", pin)._tool_manager
    stopped = asyncio.run(stale.call_tool("report", {})).structuredContent
    assert stopped["gaps"][0]["reason"] == "source_contract_changed"
    assert calls == ["directory", "inventory"]
    updated = build("v2", revision(stale, "inventory"))._tool_manager
    assert "report" not in {tool.name for tool in stale.list_tools()}
    assert "report" not in {
        row["name"] for row in stale.dispatch_snapshot().entries.values()
    }
    rejected = stale.runtime.read_admission["tools"]["report"]
    assert revision(updated, "report") != rejected["parent_revision"]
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


@pytest.mark.parametrize("single", [True, False])
def test_admission_receipt_tracks_pins_without_data_access(
    published_reads, tmp_path, single
):
    from data_gateway.progressive_discovery import fingerprint

    build, calls, revision, _, pin = published_reads
    path = tmp_path / "contract-publication.json"
    server = build("v1", pin, single=single)
    receipt = server.toolset_runtime.read_admission
    assert receipt == json.loads(path.read_text())["read_admission"]
    assert receipt["source_accessed"] is False
    assert receipt["revision"] == fingerprint(receipt["tools"])
    parent = receipt["tools"]["report"]
    assert parent["status"] == "admitted"
    assert parent["parent_revision"] == revision(server._tool_manager, "report")
    assert "read_admission" not in server.toolset_runtime.catalog()
    stale = build("v2", pin, single=single)
    held = json.loads(path.read_text())
    assert held["read_admission"]["tools"]["report"]["status"] == "held"
    assert stale.toolset_runtime.published == {"inventory", "directory"}
    # Changes to a held package update its private receipt only.
    build("v2", "f" * 64, single=single)
    other = json.loads(path.read_text())
    assert other["contract_updated_at"] == held["contract_updated_at"]
    assert other["read_admission"]["revision"] != held["read_admission"]["revision"]
    build("v2")
    assert "read_admission" not in json.loads(path.read_text())
    assert not calls


@pytest.mark.parametrize(
    "unsafe,reason",
    [
        ("inventory", "invalid_read_dependency"),
        ("report", "invalid_composition"),
    ],
)
def test_unsafe_composition_held_before_publication(published_reads, unsafe, reason):
    build, calls, _, _, pin = published_reads
    runtime = build("v1", pin, unsafe=unsafe).toolset_runtime
    assert runtime.read_admission["tools"]["report"]["reason"] == reason
    assert "report" not in runtime.published and not calls


def test_admin_disable_and_restore_source_recomputes_admission(
    published_reads, tmp_path
):
    import httpx

    build, calls, _, _, pin = published_reads
    server = build("v1", pin)

    async def scenario():
        transport = httpx.ASGITransport(app=server.streamable_http_app())
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost"
        ) as client:

            async def admin(**payload):
                response = await client.post("/admin/toolsets", json=payload)
                assert response.status_code == 200, response.text
                return response.json()

            initial = await admin(action="catalog")
            disabled = await admin(
                action="set_activation", provider_id="fixture", enabled=False
            )
            assert "report" not in disabled["published_tools"]
            assert "directory" in disabled["published_tools"]
            rejected = await client.post(
                "/admin/toolsets",
                json={
                    "action": "verify_tool",
                    "name": "report",
                    "arguments": {},
                },
            )
            assert rejected.status_code == 400 and not calls
            receipt = disabled["read_admission"]
            assert receipt["tools"]["report"]["reason"] == "source_not_published"
            assert receipt == (await admin(action="catalog"))["read_admission"]
            assert (
                receipt
                == json.loads((tmp_path / "contract-publication.json").read_text())[
                    "read_admission"
                ]
            )
            enabled = await admin(
                action="set_activation", provider_id="fixture", enabled=True
            )
            assert "report" in enabled["published_tools"]
            assert enabled["read_admission"] == initial["read_admission"]
            assert not calls
            verified = await admin(action="verify_tool", name="report", arguments={})
            steps = verified["response"]["structuredContent"]["provenance"][
                "controlled_reads"
            ]
            assert [step["name"] for step in steps] == ["directory", "inventory"]

    asyncio.run(scenario())
    assert calls == ["directory", "inventory"]


def test_admission_rolls_back_with_failed_activation(
    published_reads, tmp_path, monkeypatch
):
    import httpx
    from data_gateway.toolset_management import ToolsetManagement

    build, calls, _, _, pin = published_reads
    server = build("v1", pin)
    path = tmp_path / "contract-publication.json"
    prior = path.read_bytes()
    observed = []

    def fail_after_receipt(self, entries):
        observed.append(
            json.loads(path.read_text())["read_admission"]["tools"]["report"]["status"]
        )
        raise OSError("synthetic failure")

    monkeypatch.setattr(ToolsetManagement, "_write_active", fail_after_receipt)

    async def scenario():
        transport = httpx.ASGITransport(app=server.streamable_http_app())
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost"
        ) as client:
            failed = await client.post(
                "/admin/toolsets",
                json={
                    "action": "set_activation",
                    "provider_id": "fixture",
                    "enabled": False,
                },
            )
            assert failed.status_code == 502
            current = (
                await client.post("/admin/toolsets", json={"action": "catalog"})
            ).json()
            assert current["read_admission"] == json.loads(prior)["read_admission"]
            assert "report" in current["published_tools"]

    asyncio.run(scenario())
    assert observed == ["held"]
    assert path.read_bytes() == prior
    assert "report" in build("v1", pin).toolset_runtime.published
    assert not calls


def test_held_details_not_exposed_by_public_call(published_reads):
    build, calls, _, _, pin = published_reads
    manager = build("v2", pin)._tool_manager
    with access_scope(ProviderGrant(frozenset({"application"}))):
        response = asyncio.run(manager.call_tool("report", {})).structuredContent
        assert response["data"] == {"complete": False, "executed": False}
        assert pin not in str(response) and "inventory" not in str(response)
        assert "read_admission" not in str(manager.dispatch_snapshot().entries)
    with access_scope(ProviderGrant(frozenset({"fixture"}))):
        with pytest.raises(ValueError, match="not authorized"):
            asyncio.run(manager.call_tool("report", {}))
    assert not calls
