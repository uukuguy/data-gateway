from copy import deepcopy

from data_gateway.progressive_discovery import Snapshot
from test_capability_discovery_sections import fixture


def setup_catalog():
    service, sample = fixture()
    runtime = service.runtime
    runtime.tools.clear()
    runtime.published.clear()

    def add(name, provider, group="data", declared=True):
        tool = deepcopy(sample)
        tool.definition.tool_id = tool.definition.name = name
        tool.definition.toolset_id = group
        runtime.groups[group] = runtime.groups["data"]
        tool.provider_metadata["provider_id"] = provider
        tool.metadata["discovery_entry"] = declared
        tool.annotations = dict(readOnlyHint=True, destructiveHint=False)
        runtime.tools[name] = tool
        runtime.published.add(name)
        return tool

    return service, add


def snapshot(service):
    return Snapshot(service, {"instance_id": "opaque"}, "grants")


def test_unknown_providers_share_hints_across_pages_and_filters():
    service, add = setup_catalog()
    add("a1", "first")
    add("a2", "first")
    add("z", "second", "extra")
    add("search_gateway_dictionary", "first", declared=False)
    snap = snapshot(service)
    first = snap.catalog(dict(view="tools", limit=1))
    following = snap.catalog(
        dict(
            view="tools",
            limit=1,
            cursor=first["next_cursor"],
            publication_revision=snap.revision,
        )
    )
    assert (
        first["entry_tools"]
        == following["entry_tools"]
        == ["search_gateway_dictionary", "z", "a1", "a2"]
    )
    assert snap.catalog(dict(view="tools", toolset_id="extra"))["entry_tools"] == ["z"]
    service.runtime.published.remove("z")
    after = snapshot(service)
    assert after.revision != snap.revision
    assert "z" not in after.catalog(dict(view="tools"))["entry_tools"]


def test_only_explicit_non_destructive_read_entries_and_cap():
    service, add = setup_catalog()
    add("write", "one").annotations["readOnlyHint"] = False
    add("unknown", "two").annotations = None
    add("unsafe", "three").annotations["destructiveHint"] = True
    new = add("custom", "four", declared=False)
    before = snapshot(service)
    assert not before.catalog(dict(view="tools"))["entry_tools"]
    new.metadata["discovery_entry"] = True
    after = snapshot(service)
    assert after.revision != before.revision
    assert after.catalog(dict(view="tools"))["entry_tools"] == ["custom"]
    for i in range(20):
        add(f"extra{i}", "four")
    assert len(snapshot(service).catalog(dict(view="tools"))["entry_tools"]) == 16


def test_capstone_reads_only_authorized_custom_entries(tmp_path, monkeypatch):
    import asyncio
    import json
    from secrets import token_hex

    import pytest
    from data_gateway.http_middleware import BearerMiddleware
    from data_gateway.server import create_server
    from data_gateway.service import Gateway
    from scripts.check_capstone_months import serve
    from scripts.check_capstone_native_grants import write_grants
    from test_registration_contract import document

    adapter = pytest.importorskip("capstone_agent.data_gateway_mcp")
    monkeypatch.setenv("DATA_GATEWAY_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DATA_GATEWAY_ACCESS_FILE", str(tmp_path / "access.json"))
    paths = []
    for provider in ("east", "west"):
        data = document()
        data["id"] = data["metadata"]["provider_id"] = provider
        data["provider"] = provider
        tool = data["tools"][0]
        tool["name"] = provider + "_start"
        tool["metadata"]["discovery_entry"] = True
        paths.append(provider + ".json")
        (tmp_path / paths[-1]).write_text(json.dumps(data))
    config = tmp_path / "gateway.json"
    config.write_text(
        json.dumps(dict(limits=dict(cache_path=None), toolset_sources=paths))
    )
    token = token_hex(24)
    write_grants(tmp_path, {token: dict(providers=["east", "west"])})
    server = create_server(Gateway.from_file(config))
    app = BearerMiddleware(server.streamable_http_app(), token_hex(24))

    async def check():
        async with serve(tmp_path, app, adapter) as make:
            client = make("client.json", token)
            for allowed in (["east", "west"], ["west"], ["east"]):
                write_grants(tmp_path, {token: dict(providers=allowed)})
                catalog = await client.prepare()
                assert [
                    catalog["tools"][key]["name"] for key in catalog["entry_tools"]
                ] == [name + "_start" for name in allowed]

    asyncio.run(check())
