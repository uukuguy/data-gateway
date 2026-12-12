import asyncio
from copy import deepcopy
import json

import pytest

from scripts.check_capstone_sources import check_sources
from test_capstone_catalog import catalog


class Client:
    def __init__(self):
        self.catalog = catalog()
        self.calls = []
        self.responses = {}
        self.inputs = {}
        for index in (1, 2):
            name = f"renamed-{index}"
            self.catalog["tools"][name] = dict(
                name=name,
                annotations=dict(
                    readOnlyHint=True, destructiveHint=False, openWorldHint=False
                ),
                progressive=dict(
                    provider_id=f"private-{index}",
                    tool_contract_revision="v2",
                    capability=dict(
                        semantics=dict(
                            exploration=dict(role="source-description/1", arguments={})
                        )
                    ),
                ),
            )
            origin = dict(
                source_instance="private-source",
                service_instance=f"private-service-{index}",
                data_environment="historical_copy",
            )
            self.inputs[name] = dict(inputSchema=dict(type="object", properties={}))
            self.responses[name] = dict(
                status="ok",
                provenance=origin,
                data=dict(
                    **origin,
                    read_only_api=True,
                    environment_basis="service_configuration",
                ),
            )

    async def prepare(self):
        return deepcopy(self.catalog)

    async def exact_contracts(self, names, current):
        return self.inputs

    async def call(self, key, args, current):
        assert not args
        self.calls.append(key)
        return dict(structuredContent=self.responses[key])


def test_role_based_checks_group_shared_ids_and_never_infer_production():
    client = Client()
    report = asyncio.run(check_sources(client, "historical_copy"))
    assert client.calls == ["renamed-1", "renamed-2"]
    assert report["distinct_source_ids"] == report["providers_without_description"] == 1
    assert report["distinct_service_ids"] == 2
    assert report["stop_reason"] is None
    assert (
        not report["independent_evidence_verified"]
        and not report["production_verified"]
    )
    assert "private" not in json.dumps(report)
    assert (
        asyncio.run(check_sources(client, "live_production"))["stop_reason"]
        == "environment_mismatch"
    )


@pytest.mark.parametrize("unsafe", ["annotation", "schema", "duplicate"])
def test_preflight_all_descriptions_before_dispatch(unsafe):
    client = Client()
    tool = client.catalog["tools"]["renamed-2"]
    if unsafe == "annotation":
        tool["annotations"]["readOnlyHint"] = False
    elif unsafe == "duplicate":
        tool["progressive"]["provider_id"] = "private-1"
    else:
        client.inputs["renamed-2"]["inputSchema"]["required"] = ["argument"]
    with pytest.raises(ValueError):
        asyncio.run(check_sources(client, "synthetic"))
    assert not client.calls


def test_no_declarations_or_unknown_stops():
    client = Client()
    for packet in client.responses.values():
        packet["data"]["environment_basis"] = "not_declared"
        packet["data"]["data_environment"] = packet["provenance"][
            "data_environment"
        ] = "unknown"
    assert (
        asyncio.run(check_sources(client, "synthetic"))["stop_reason"]
        == "environment_unknown"
    )
    client.catalog = catalog()
    assert (
        asyncio.run(check_sources(client, "synthetic"))["stop_reason"]
        == "no_source_description"
    )


@pytest.mark.parametrize("change", ["provenance", "source", "view"])
def test_discard_partial_evidence_on_conflict_or_reauthorization(change):
    client = Client()
    packet = client.responses["renamed-2"]
    if change == "view":
        original = client.prepare

        async def prepare():
            result = await original()
            if client.calls:
                result["progressive"]["access_view_id"] = "new"
            return result

        client.prepare = prepare
    else:
        packet["data"]["data_environment"] = "synthetic"
        if change == "source":
            packet["provenance"]["data_environment"] = "synthetic"
    with pytest.raises(ValueError):
        asyncio.run(check_sources(client, "historical_copy"))
