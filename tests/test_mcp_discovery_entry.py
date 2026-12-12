from types import SimpleNamespace

import pytest
from mcp.types import Tool

from data_gateway.capability_summary import DISCOVERY_ENTRY
from data_gateway.mcp_adaptation import native_contract
from data_gateway.server import RegisteredToolManager
from data_gateway.toolset_import import draft
from test_capability_discovery_sections import fixture
from test_mcp_refresh import EFFECTS, classification, docs, native, refresh


def test_native_marker_survives_renaming_without_importing_arbitrary_metadata():
    tool = Tool(**native(), _meta={DISCOVERY_ENTRY: True, "untrusted": "ignore"})
    for aliases in (True, False):
        member = draft(
            {
                "read_a": tool.model_dump(
                    mode="json", by_alias=aliases, exclude_none=True
                )
            },
            connection_id="source",
            selections={"read_a": "renamed"},
            toolset_id="directory",
            title="Directory",
            description="Directory",
            provider="team",
            version="1",
            environment_id=None,
        )["tools"][0]
        assert member["name"] == "renamed"
        assert member["metadata"] == {"discovery_entry": True}


@pytest.mark.parametrize("value", ["true", 1, False, None, {}])
def test_invalid_marker_is_ignored(value):
    t = dict(native(), meta={DISCOVERY_ENTRY: value})
    document, _ = refresh([t], seed=classification())
    assert "metadata" not in docs(document)[0]["tools"][0]


def test_refresh_withdraws_hint_and_preserves_reviewed_adapter():
    t = dict(native(complete=False), meta={DISCOVERY_ENTRY: True})
    override = dict(
        native_contract=native_contract(t),
        output_schema={"type": "object"},
        annotations=EFFECTS,
        output_mode="text_json_object",
        review_note="reviewed",
    )
    first, _ = refresh([t], seed=classification(), overrides={"read_a": override})
    meta = docs(first)[0]["tools"][0]["metadata"]
    assert meta["discovery_entry"] is True
    t.pop("meta")
    second, report = refresh([t], docs(first))
    assert report["ready"] == ["read_a"]
    assert docs(second)[0]["tools"][0]["metadata"] == {
        "mcp_adapter": meta["mcp_adapter"]
    }


def test_reexport_uses_effects_and_does_not_promote_unsafe_tool():
    service, tool = fixture()
    tool.metadata["discovery_entry"] = True
    tool.annotations = dict(EFFECTS)
    manager = RegisteredToolManager(
        SimpleNamespace(list_tools=lambda: []), service.runtime
    )
    assert manager.list_tools()[0].meta[DISCOVERY_ENTRY] is True
    tool.annotations["readOnlyHint"] = False
    assert DISCOVERY_ENTRY not in manager.list_tools()[0].meta


def test_role_requires_explicit_closed_world_no_argument_entry():
    from data_gateway.capability_summary import DISCOVERY_ROLE, SOURCE_DESCRIPTION

    t = dict(native(), meta={DISCOVERY_ENTRY: True, DISCOVERY_ROLE: SOURCE_DESCRIPTION})

    def imported():
        result, _ = refresh([t], seed=classification())
        return docs(result)[0]["tools"][0]

    assert (
        imported()["contract"]["capability_summary"]["exploration"]["role"]
        == SOURCE_DESCRIPTION
    )
    t["inputSchema"]["properties"]["q"] = {"type": "string"}
    assert "contract" not in imported()
    t["inputSchema"]["properties"].clear()
    t["annotations"]["openWorldHint"] = True
    assert "contract" not in imported()
    t["annotations"]["openWorldHint"] = False
    t["meta"].pop(DISCOVERY_ENTRY)
    assert "contract" not in imported()


@pytest.mark.parametrize(
    "role", ["table-search/1", "query-preflight/1", "custom-operation/2"]
)
def test_operation_role_survives_refresh_summary_and_reexport(role):
    key = "data-gateway/operation-role"
    upstream = dict(native(), meta={key: role})
    first, _ = refresh([upstream], seed=classification())
    member = docs(first)[0]["tools"][0]
    assert member["contract"]["capability_summary"]["operation_role"] == role
    service, tool = fixture(member["contract"])
    tool.annotations = dict(EFFECTS)
    manager = RegisteredToolManager(
        SimpleNamespace(list_tools=lambda: []), service.runtime
    )
    assert manager.list_tools()[0].meta[key] == role
    assert (
        service.discover()["tools"][0]["capability"]["semantics"]["operation_role"]
        == role
    )
    second, _ = refresh([native()], docs(first))
    assert "operation_role" not in str(docs(second)[0]["tools"][0])


@pytest.mark.parametrize(
    "role", ["bad role/1", "query/0", "query", "a" * 65 + "/1", {}, None]
)
def test_malformed_operation_roles_are_not_imported(role):
    t = dict(native(), meta={"data-gateway/operation-role": role})
    document, _ = refresh([t], seed=classification())
    assert "operation_role" not in str(docs(document)[0]["tools"][0])
