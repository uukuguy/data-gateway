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
