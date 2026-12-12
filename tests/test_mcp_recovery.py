"""Native recovery hints are namespaced, scoped, and never dispatch a tool."""

from copy import deepcopy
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
