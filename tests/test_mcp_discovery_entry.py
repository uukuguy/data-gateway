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


@pytest.mark.parametrize("wire_key", ["meta", "_meta"])
def test_search_hints_survive_publication_and_withdrawal_without_granting_roles(
    wire_key,
):
    semantics = dict(
        search_aliases=[" 字段检索 ", "字段检索", "按注释查表"],
        applicable_questions=["哪些表包含指定字段？"],
        companion_tools=["unreviewed"],
        exploration={"role": "source-description/1", "arguments": {}},
        operation_role="query-execution/1",
        purpose="replace description",
        data_access={"trusted": True},
    )
    source = dict(
        native(), **{wire_key: {"data-gateway/capability": {"semantics": semantics}}}
    )
    first, _ = refresh([source], seed=classification())
    member = docs(first)[0]["tools"][0]
    assert member["contract"]["capability_summary"] == {
        "search_aliases": ["字段检索", "按注释查表"],
        "applicable_questions": ["哪些表包含指定字段？"],
    }
    service, _ = fixture(member["contract"])
    capability = service.discover()["tools"][0]["capability"]
    assert capability["semantics"]["search_aliases"] == ["字段检索", "按注释查表"]
    assert "metadata" not in member
    second, report = refresh([native()], docs(first))
    assert "search_aliases" not in str(docs(second)[0]["tools"][0])
    assert report["changed"]


@pytest.mark.parametrize(
    "bad", [["a"] * 7, [1], [{}], ["bad\ntext"], [" "], ["a" * 49], "raw"]
)
def test_invalid_aliases_do_not_drop_the_valid_question_or_role(bad):
    source = dict(
        native(),
        meta={
            "data-gateway/operation-role": "table-search/1",
            "data-gateway/capability": {
                "semantics": {"search_aliases": bad, "applicable_questions": ["查表"]}
            },
        },
    )
    doc, _ = refresh([source], seed=classification())
    summary = docs(doc)[0]["tools"][0]["contract"]["capability_summary"]
    assert summary == {
        "operation_role": "table-search/1",
        "applicable_questions": ["查表"],
    }


@pytest.mark.parametrize(
    "boundary", [None, ["x" * 129], ["one", "two"], ["x\ny"], [" "], ["需要独立复核"]]
)
def test_refresh_keeps_selection_conditions_together(boundary):
    conditions = dict(prerequisites=["使用已核准来源"], out_of_scope=["需要独立复核"])

    def source(fields):
        return dict(
            native(),
            meta={
                "data-gateway/capability": {
                    "semantics": dict(fields, search_aliases=["查表"])
                }
            },
        )

    first, _ = refresh([source(conditions)], seed=classification())
    first_summary = docs(first)[0]["tools"][0]["contract"]["capability_summary"]
    assert first_summary == dict(conditions, search_aliases=["查表"])
    updated, _ = refresh([source(dict(conditions, out_of_scope=boundary))], docs(first))
    after = docs(updated)[0]["tools"][0]["contract"]["capability_summary"]
    assert after == (
        first_summary
        if boundary == conditions["out_of_scope"]
        else {"search_aliases": ["查表"]}
    )
