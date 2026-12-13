"""Native recovery hints are namespaced, scoped, and never dispatch a tool."""

from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest
from mcp.types import CallToolResult, ToolAnnotations

from data_gateway.mcp_adaptation import RECOVERY_HINT, published_recovery
from data_gateway.provider_access import ProviderGrant, access_scope
from data_gateway.toolset_registry import ExecutionBinding, ToolDefinition
from data_gateway.toolset_runtime import RegisteredTool


def tool(name, native, role, connection="source"):
    schema = dict(
        type="object",
        properties={
            "table": {"type": "string"},
            "expected_source_revision": {"type": "string"},
        },
        required=["table"],
        additionalProperties=False,
    )
    return RegisteredTool(
        ToolDefinition(
            name,
            name,
            "set",
            "",
            schema,
            None,
            ExecutionBinding("mcp", connection + "/" + native),
        ),
        None,
        ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
        contract={"capability_summary": {"operation_role": role}},
        provider_metadata={"provider_id": "authorized"},
    )


def fixture():
    source = tool("check", "prepare", "query-preflight/1")
    target = tool("renamed", "describe", "table-description/1")
    runtime = SimpleNamespace(
        tools={"check": source, "renamed": target}, published={"check", "renamed"}
    )
    action = dict(tool="describe", arguments={"table": "main.detail"})
    response = CallToolResult(
        content=[],
        structuredContent=dict(
            status="error",
            data={},
            error=dict(
                reason="invalid_request", scope=dict(executed=False, next_action=action)
            ),
        ),
        _meta={RECOVERY_HINT: {"name": "forged"}, "unrelated": True},
    )
    arguments = dict(
        request={"table": "main.base", "joins": [{"table": "main.detail"}]},
        expected_source_revision="pin",
    )
    return runtime, source, target, arguments, response


def test_public_hint_preserves_native_result_and_caller_constraints():
    runtime, source, _, args, response = fixture()
    before = deepcopy(response)
    out = published_recovery(response, runtime, source, args)
    assert response == before and out.structuredContent == before.structuredContent
    assert out.meta == {
        "unrelated": True,
        RECOVERY_HINT: {"name": "renamed", "operation_role": "table-description/1"},
    }


@pytest.mark.parametrize(
    "case",
    [
        "revoked",
        "grant",
        "replaced",
        "offline",
        "held",
        "failed_validation",
        "foreign",
        "other_connection",
        "ambiguous",
        "unsafe",
        "wrong_role",
        "extra_argument",
        "unrequested_table",
        "incompatible_guard",
        "executed",
        "transport_error",
    ],
)
def test_unavailable_or_untrusted_action_removes_even_a_forged_hint(case):
    runtime, source, target, args, response = fixture()
    scope = response.structuredContent["error"]["scope"]
    if case == "offline":
        runtime.published.remove("renamed")
    elif case == "held":
        runtime.read_admission = {"tools": {"renamed": {"status": "held"}}}
    elif case == "failed_validation":

        def unavailable():
            raise ValueError("validator unavailable")

        target.input_validator = unavailable
    elif case == "replaced":
        runtime = None
    elif case == "foreign":
        target.provider_metadata["provider_id"] = "different"
    elif case == "other_connection":
        runtime.tools["renamed"] = tool(
            "renamed", "describe", "table-description/1", "other"
        )
    elif case == "ambiguous":
        runtime.tools["duplicate"] = tool(
            "duplicate", "describe", "table-description/1"
        )
        runtime.published.add("duplicate")
    elif case == "unsafe":
        target.annotations.openWorldHint = True
    elif case == "wrong_role":
        target.contract["capability_summary"]["operation_role"] = "query-execution/1"
    elif case == "extra_argument":
        scope["next_action"]["arguments"]["expected_source_revision"] = "changed"
    elif case == "unrequested_table":
        scope["next_action"]["arguments"]["table"] = "main.other"
    elif case == "incompatible_guard":
        del target.definition.input_schema["properties"]["expected_source_revision"]
    elif case == "executed":
        scope["executed"] = True
    elif case == "transport_error":
        response.isError = True
    grant = ProviderGrant(frozenset() if case == "grant" else frozenset({"authorized"}))
    with access_scope(grant, validate=lambda: case != "revoked"):
        out = published_recovery(response, runtime, source, args)
    assert out.meta == {"unrelated": True}
    assert out.structuredContent == response.structuredContent


@pytest.mark.parametrize(
    "case",
    [
        "missing",
        "stale",
        "unlinked",
        "wrong_path",
        "wrong_reason",
        "unsafe",
        "other_environment",
        "offline",
        "executed",
        "unconfirmed",
        "ambiguous",
        "held",
        "incompatible",
        "revoked",
        "accessed",
    ],
)
def test_preflight_recovery_requires_an_explicit_compatible_companion(case):
    runtime, source, target, args, response = fixture()
    source.contract["capability_summary"] = dict(
        operation_role="query-execution/1", companion_tools=["describe"]
    )
    target.contract["capability_summary"] = dict(operation_role="query-preflight/1")
    schema = target.definition.input_schema
    del schema["properties"]["table"]
    schema["properties"]["request"] = {"type": "object"}
    schema["required"] = ["request"]
    scope = dict(
        executed=False, next_action="prepare_again", path="/expected_query_ref"
    )
    error = response.structuredContent["error"]
    error["scope"] = scope
    if case in ("missing", "accessed"):
        error["reason"] = "query_ref_required"
        scope["source_accessed"] = case == "accessed"
    else:
        args["expected_query_ref"] = "private-stale-plan"
    if case == "unlinked":
        source.contract["capability_summary"]["companion_tools"] = []
    elif case == "wrong_path":
        scope["path"] = "/request/join_key_check"
    elif case == "wrong_reason":
        error["reason"] = "source_revision_mismatch"
    elif case == "unsafe":
        target.annotations.openWorldHint = True
    elif case == "other_environment":
        target.definition = replace(
            target.definition,
            execution=ExecutionBinding("mcp", "source/describe", "other"),
        )
    elif case == "offline":
        runtime.published.remove("renamed")
    elif case == "executed":
        scope["executed"] = True
    elif case == "unconfirmed":
        del scope["executed"]
    elif case == "ambiguous":
        runtime.tools["second"] = tool("second", "alias", "query-preflight/1")
        runtime.published.add("second")
        source.contract["capability_summary"]["companion_tools"].append("alias")
    elif case == "held":
        runtime.read_admission = {"tools": {"renamed": {"status": "held"}}}
    elif case == "incompatible":
        del schema["properties"]["expected_source_revision"]
    with access_scope(
        ProviderGrant(frozenset({"authorized"})), validate=lambda: case != "revoked"
    ):
        out = published_recovery(response, runtime, source, args)
    expected = {"unrelated": True}
    if case in ("missing", "stale"):
        expected[RECOVERY_HINT] = {
            "name": "renamed",
            "operation_role": "query-preflight/1",
        }
    assert out.meta == expected
    assert out.structuredContent == response.structuredContent


@pytest.mark.parametrize(
    "case",
    [
        "description",
        "preflight",
        "join",
        "refresh",
        "wrong_field",
        "wrong_join",
        "changed_value",
        "extra",
        "wrong_role",
        "offline",
        "revoked",
        "wrong_connection",
        "numeric_refresh",
        "different_query",
        "incompatible_guard",
        "ambiguous",
    ],
)
def test_catalog_recovery_is_bound_to_rejected_table(case):
    runtime, source, target, args, response = fixture()
    target.contract["capability_summary"]["operation_role"] = "table-search/1"
    schema = target.definition.input_schema
    schema["properties"].update(query={"type": "string"}, refresh={"type": "boolean"})
    schema["required"] = []
    table = "main.detail"
    scope = response.structuredContent["error"]["scope"]
    scope.update(path="/request/joins/0/table", value=table)
    action = scope["next_action"]
    action["arguments"] = {"query": table}
    if case == "description":
        source.contract["capability_summary"]["operation_role"] = "table-description/1"
        args = dict(table=table, expected_source_revision="pin")
        scope["path"] = "/table"
    elif case == "preflight":
        scope["path"] = "/request/table"
        args["request"]["table"] = table
    elif case == "join":
        source.contract["capability_summary"]["operation_role"] = "query-execution/1"
    elif case == "refresh":
        action["arguments"] = {"refresh": True}
    elif case == "wrong_field":
        scope["path"] = "/request/columns/0"
    elif case == "wrong_join":
        scope["path"] = "/request/joins/1/table"
    elif case == "changed_value":
        scope["value"] = "other"
    elif case == "extra":
        action["arguments"]["limit"] = 100
    elif case == "wrong_role":
        target.contract["capability_summary"]["operation_role"] = "query-preflight/1"
    elif case == "offline":
        runtime.published.remove("renamed")
    elif case == "wrong_connection":
        target.definition = replace(
            target.definition, execution=ExecutionBinding("mcp", "foreign/describe")
        )
    elif case == "numeric_refresh":
        action["arguments"] = {"refresh": 1}
    elif case == "different_query":
        action["arguments"] = {"query": "other"}
    elif case == "incompatible_guard":
        del schema["properties"]["expected_source_revision"]
    elif case == "ambiguous":
        runtime.tools["duplicate"] = deepcopy(target)
        runtime.published.add("duplicate")
    with access_scope(
        ProviderGrant(frozenset({"authorized"})), validate=lambda: case != "revoked"
    ):
        result = published_recovery(response, runtime, source, args)
    expected = {"unrelated": True}
    if case in ("description", "preflight", "join", "refresh"):
        expected[RECOVERY_HINT] = dict(name="renamed", operation_role="table-search/1")
    assert result.meta == expected
    assert result.structuredContent == response.structuredContent


@pytest.mark.parametrize(
    "change",
    [
        "ok",
        "joined",
        "wrong_path",
        "missing_digest",
        "already_executed",
        "replay",
        "foreign",
        "offline",
    ],
)
def test_field_recovery_can_only_describe_the_bound_base_table(change):
    runtime, source, target, args, response = fixture()
    args["request"]["expected_field_context_sha256"] = "a" * 64
    error = response.structuredContent["error"]
    error["reason"] = "field_context_changed"
    scope = error["scope"]
    scope["path"] = "/request/expected_field_context_sha256"
    if change != "joined":
        scope["next_action"]["arguments"] = {"table": "main.base"}
    if change == "wrong_path":
        scope["path"] = "/expected_query_ref"
    elif change == "missing_digest":
        del args["request"]["expected_field_context_sha256"]
    elif change == "already_executed":
        scope["executed"] = True
    elif change == "replay":
        scope["next_action"] = "prepare_again"
    elif change == "foreign":
        runtime.tools["renamed"] = tool(
            "renamed", "describe", "table-description/1", "other"
        )
    elif change == "offline":
        runtime.published.remove("renamed")
    out = published_recovery(response, runtime, source, args)
    if change == "ok":
        assert out.meta[RECOVERY_HINT] == dict(
            name="renamed", operation_role="table-description/1"
        )
    else:
        assert RECOVERY_HINT not in out.meta
