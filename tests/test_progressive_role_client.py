import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from data_gateway.progressive_discovery import BASE, EXTENSION, decode_request
from scripts.progressive_mcp_client import ProgressiveClient
from test_provider_entry_tools import setup_catalog, snapshot


def fixture():
    service, add = setup_catalog()
    for provider in ("one", "two"):
        for index, role in enumerate((None, "query-preflight/1", "query-execution/1")):
            name = f"{provider}_{index}"
            tool = add(name, provider, declared=not index)
            tool.annotations["openWorldHint"] = False
            tool.definition.input_schema = {"type": "object", "properties": {}}
            summary = {}
            if index:
                summary["operation_role"] = role
            else:
                summary["exploration"] = {
                    "role": "source-description/1",
                    "arguments": {},
                }
            if index < 2:
                summary["companion_tools"] = [f"{provider}_{index + 1}"]
            tool.contract["capability_summary"] = summary
    snap = snapshot(service)
    requests = []

    class Session:
        mutate = None

        async def read_resource(self, uri):
            method, raw = str(uri).removeprefix(BASE).split("/")
            args = decode_request(raw)
            requests.append((method, args))
            packet = snap.handle(method, args)
            if self.mutate:
                self.mutate(packet, args)
            return SimpleNamespace(contents=[SimpleNamespace(text=json.dumps(packet))])

    initialized = SimpleNamespace(
        capabilities=SimpleNamespace(
            experimental={EXTENSION: deepcopy(snap.declaration())}
        )
    )
    return ProgressiveClient(Session(), initialized), requests


ROLES = ["query-preflight/1", "query-execution/1"]


def test_role_path_reads_only_filtered_catalog_and_selected_schemas():
    client, requests = fixture()
    path = asyncio.run(client.read_path("one", ROLES))
    assert [e["name"] for e in path] == ["one_0", "one_1", "one_2"]
    assert [m for m, _ in requests] == ["catalog"] * 3 + ["contracts"]
    for _, args in requests[:3]:
        assert args["provider_id"] == "one"
        assert "operation_role" in args or "discovery_role" in args
    assert len(requests[-1][1]["requests"]) == 3


@pytest.mark.parametrize(
    "change", ["view", "revision", "duplicate", "count", "filter", "cursor"]
)
def test_broken_continuation_never_returns_partial_matches(change):
    client, requests = fixture()

    def corrupt(packet, args):
        if "cursor" not in args:
            return
        if change == "view":
            packet["access_view_id"] = "other"
        elif change == "revision":
            packet["publication_revision"] = "other"
        elif change == "duplicate":
            packet["items"][0]["name"] = "one_1"
        elif change == "count":
            packet["total"] += 1
        elif change == "filter":
            packet["items"][0]["capability"]["semantics"]["operation_role"] = "other/1"
        else:
            packet["next_cursor"] = args["cursor"]
            packet["truncated"] = True

    client.session.mutate = corrupt
    with pytest.raises(ValueError):
        asyncio.run(client.find_tools(operation_role=ROLES[0], limit=1))
    assert len(requests) == 2 and not client.cache


def test_no_silent_unfiltered_fallback_on_old_server():
    client, requests = fixture()
    del client.declaration["entries"]["catalog"]["input_schema"]["properties"][
        "operation_role"
    ]
    with pytest.raises(ValueError, match="unsupported"):
        asyncio.run(client.find_tools(operation_role=ROLES[0]))
    assert not requests


@pytest.mark.parametrize("change", ["unsafe", "unlinked", "truncated", "foreign"])
def test_invalid_steps_never_get_contracts(change):
    client, requests = fixture()

    def corrupt(packet, args):
        if args.get("operation_role") != ROLES[0]:
            return
        entry = packet["items"][0]
        if change == "unsafe":
            entry["effects"]["readOnlyHint"] = False
        elif change == "unlinked":
            entry["capability"]["semantics"]["companion_tools"] = []
        elif change == "truncated":
            entry["capability"]["truncated_fields"] = ["companion_tools"]
        else:
            entry["provider_id"] = "other"

    client.session.mutate = corrupt
    with pytest.raises(ValueError):
        asyncio.run(client.read_path("one", ROLES))
    assert all(method == "catalog" for method, _ in requests)


def test_partial_batch_stops_then_fetches_only_missing_contract():
    client, requests = fixture()

    def omit(packet, args):
        if "requests" in args:
            packet["status"] = "partial"
            item = packet["items"][-1]
            item["status"] = "error"
            item.pop("sections")

    client.session.mutate = omit
    with pytest.raises(ValueError, match="exact_contract_not_acquired"):
        asyncio.run(client.read_path("one", ROLES))
    client.session.mutate = None
    path = asyncio.run(client.read_path("one", ROLES))
    batches = [args["requests"] for method, args in requests if method == "contracts"]
    assert list(map(len, batches)) == [3, 1]
    assert batches[1][0]["tool_key"] == path[-1]["tool_key"]


def test_multiple_pages_preserve_filter_and_no_matches_are_empty():
    client, requests = fixture()
    results = asyncio.run(client.find_tools(operation_role=ROLES[0], limit=1))
    assert [row["name"] for row in results] == ["one_1", "two_1"]
    assert all(r["operation_role"] == ROLES[0] for _, r in requests)
    assert asyncio.run(client.find_tools(operation_role="other/1")) == []
    assert not client.cache
