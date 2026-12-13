"""Business outcomes must survive native MCP passthrough without logging payloads."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult

from data_gateway.diagnostic_mcp import DiagnosticFastMCP
from data_gateway.toolset_runtime import record_business_status


@pytest.mark.parametrize(
    "packet,code",
    [
        (
            {
                "status": "error",
                "error": {"reason": "invalid_request", "message": "secret"},
            },
            "invalid_request",
        ),
        (
            {"status": "error", "error": {"reason": "snapshot_mismatch"}},
            "snapshot_mismatch",
        ),
        *[
            (
                {
                    "status": "error",
                    "error": {"reason": code, "scope": {"actual": "secret"}},
                },
                code,
            )
            for code in ("read_constraints_required", "query_ref_required", "data_environment_unknown", "data_environment_mismatch", "source_instance_mismatch", "service_instance_mismatch")
        ],
        ({"status": "error", "error": {"reason": "data_environment_other"}}, None),
        *[
            (
                {"status": "error", "error": {"reason": "invalid_request",
                 "message": "secret", "scope": {"path": "/expected_query_ref",
                 "next_action": "prepare_again", "executed": False, **change}}},
                code,
            )
            for change, code in [
                ({}, "query_ref_mismatch"),
                ({"path": "/request"}, "invalid_request"),
                ({"executed": True}, "invalid_request"),
                ({"next_action": "secret"}, "invalid_request"),
            ]
        ],
        *[
            (
                {"status": "error", "data": data, "error": {"reason": reason,
                 "message": "secret", "scope": scope}},
                code,
            )
            for reason, derived in [
                ("source_changed", "query_rows_discarded_source_changed"),
                ("schema_recheck_failed", "query_rows_discarded_schema_unverified"),
            ]
            for scope, data, code in [
                (dict(executed=True, rows_discarded=True), {}, derived),
                (dict(executed=True, rows_discarded=True), {"rows": ["secret"]}, reason),
                (dict(executed=True, rows_discarded=True, source_accessed=False), {}, reason),
                (dict(executed=True), {}, reason),
                (dict(executed=1, rows_discarded=True), {}, reason),
                (dict(executed=False, rows_discarded=True), {}, reason),
                (dict(executed=True, rows_discarded="true"), {}, reason),
            ]
        ],
        ({"status": "error", "gaps": [{"reason": "query_rows_discarded_source_changed"}]}, None),
        ({"status": "error", "error": {"reason": "secret"}}, None),
        ({"status": "error", "error": {"reason": ["secret"]}}, None),
        ({"status": "ok", "error": {"reason": "invalid_request"}}, None),
        (
            {"status": "partial", "gaps": [{"reason": "missing_points"}]},
            "missing_points",
        ),
        (
            {
                "status": "error",
                "gaps": [{"reason": "explicit_gap"}],
                "error": {"reason": "invalid_request"},
            },
            "explicit_gap",
        ),
    ],
)
def test_native_outcome_matches_root_and_tool(packet, code, tmp_path, monkeypatch):
    path = tmp_path / "calls.jsonl"
    monkeypatch.setenv("DATA_GATEWAY_DIAGNOSTICS_PATH", str(path))
    server = DiagnosticFastMCP("test")
    response = CallToolResult(content=[], structuredContent=packet)
    observation = {}
    record_business_status(observation, response)
    with patch.object(FastMCP, "call_tool", AsyncMock(return_value=response)):
        assert asyncio.run(server.call_tool("fixture", {})) is response
    server.diagnostics.close()
    rows = list(map(json.loads, path.read_text().splitlines()))
    assert [r["event"] for r in rows] == ["started", "finished"]
    assert rows[-1]["status"] == observation["status"] == packet["status"]
    assert rows[-1]["error_code"] == observation.get("error_code") == code
    assert "secret" not in path.read_text()


def test_denied_investigation_still_closes_root(tmp_path, monkeypatch):
    from data_gateway.investigation import META_KEY

    path = tmp_path / "calls.jsonl"
    monkeypatch.setenv("DATA_GATEWAY_DIAGNOSTICS_PATH", str(path))
    server = DiagnosticFastMCP("test")
    meta = SimpleNamespace(model_dump=lambda: {META_KEY: {"private": "secret"}})
    context = SimpleNamespace(request_context=SimpleNamespace(meta=meta))
    with (
        patch.object(server, "get_context", return_value=context),
        patch.object(FastMCP, "call_tool", AsyncMock()) as dispatch,
    ):
        response = asyncio.run(server.call_tool("fixture", {}))
        dispatch.assert_not_called()
    server.diagnostics.close()
    assert response.isError
    rows = list(map(json.loads, path.read_text().splitlines()))
    assert [r["event"] for r in rows] == ["started", "finished"]
    assert rows[-1]["status"] == "error"
    assert rows[-1]["error_code"] == "receipt_not_visible"
    assert "secret" not in path.read_text()
