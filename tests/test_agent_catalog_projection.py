import json
from copy import deepcopy

from data_gateway.progressive_discovery import Snapshot
from test_capability_discovery_sections import fixture


def test_management_inventory_stays_out_of_agent_catalog_and_contracts():
    service, tool = fixture()
    tool.provider_metadata.update(
        mcp_refresh={"pending": ["private_pending"]},
        mcp_service_id="private_id",
        self_description={"purpose": "public"},
    )
    tool.metadata.update(
        discovery_entry=True,
        mcp_adapter={
            "review_note": "private_note",
            "native_contract": {"inputSchema": {"title": "private_baseline"}},
            "output_mode": "text_json_object",
        },
    )
    service.runtime.groups["data"].metadata = tool.provider_metadata
    name = tool.definition.name
    group = dict(
        enabled=True,
        tools=[name, "private_disabled", "private_inactive"],
        published_tools=[name],
        configured_tools=[name, "private_disabled"],
        inactive_tools=["private_inactive"],
        providers=[tool.provider, "private_provider"],
        provider_lifecycle={"offline_at": "private_time"},
        metadata=tool.provider_metadata,
        registrations=[
            dict(registration_id=tool.registration_id, metadata=tool.provider_metadata),
            dict(registration_id="private_registration", metadata={}),
        ],
    )
    inventory = {"toolsets": [group]}
    original = deepcopy((inventory, tool.metadata))
    service.runtime.catalog = lambda: inventory
    discovery = service.discover()
    full = service.describe(tool_name=name)
    snapshot = Snapshot(service, {}, "view")
    assert "private_" not in json.dumps([discovery, full, snapshot.bodies])
    assert discovery["toolsets"][0]["configured_tools"] == [name]
    assert full["provider_metadata"]["self_description"]["purpose"] == "public"
    assert full["metadata"]["discovery_entry"] is True
    assert (inventory, tool.metadata) == original
    tool.metadata["mcp_adapter"]["review_note"] = "updated"
    assert Snapshot(service, {}, "view").revision == snapshot.revision
    tool.metadata["mcp_adapter"]["native_contract"] = {}
    assert Snapshot(service, {}, "view").revision != snapshot.revision
