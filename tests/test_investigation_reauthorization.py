"""Authorization must still hold when a delayed receipt is returned."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from mcp.server.fastmcp import FastMCP
from starlette.requests import Request

from data_gateway.diagnostic_mcp import DiagnosticFastMCP
from data_gateway.http_middleware import BearerMiddleware
from data_gateway.investigation import BASE, BindingStore, control_request, error_packet
from data_gateway.provider_access import ProviderGrant, access_scope


@pytest.mark.parametrize(
    "operation,change,stage",
    [
        (operation, change, stage)
        for operation in ("read", "logs", "evidence", "list")
        for change in ("grant", "publication")
        for stage in (("ledger",) if operation == "list" else ("ledger", "projection"))
    ]
    + [("evidence", "export", "projection")],
)
def test_discard_receipt_on_late_revocation(
    tmp_path, monkeypatch, operation, change, stage
):
    from data_gateway import (
        diagnostic_reader,
        investigation_logs,
        investigation_evidence,
    )

    monkeypatch.setenv("DATA_GATEWAY_INVESTIGATION_EVIDENCE_EXPORT", "allow_sanitized")
    providers = {"first", "other"}
    ledger = BindingStore(tmp_path / "ledger.sqlite", "fixture")
    handle = ledger.bind("agent", "workspace", "task", "key", providers)[
        "binding_handle"
    ]
    ledger.claim(
        "agent",
        handle,
        providers,
        "original",
        "tool",
        {},
        "first",
        "v1",
        request_id="secret-request",
    )
    ledger.finish(handle, "original", "secret-request", "ok", 1, None)

    async def serve(scope, receive, send):
        response = await control_request(
            Request(scope, receive),
            ledger,
            tmp_path / "calls.jsonl",
            lambda: frozenset(providers),
        )
        await response(scope, receive, send)

    app = BearerMiddleware(
        serve,
        "root-token",
        grants={
            "test-token": {
                "providers": sorted(providers),
                "investigation_subject": "agent",
            },
        },
    )
    method = "list_receipts" if operation == "list" else "read"
    target = ledger
    if stage == "projection":
        target, method = {
            "read": (diagnostic_reader, "read_request_stages"),
            "logs": (investigation_logs, "read_logs"),
            "evidence": (investigation_evidence, "project_evidence"),
        }[operation]
    original = getattr(target, method)

    def delayed(*args, **kwargs):
        data = original(*args, **kwargs)
        if change == "grant":
            app.grants.clear()
        elif change == "export":
            monkeypatch.delenv("DATA_GATEWAY_INVESTIGATION_EVIDENCE_EXPORT")
        else:
            providers.remove("first")
        return data

    monkeypatch.setattr(target, method, delayed)
    payload = dict(
        binding_handle=handle, workspace_id="workspace", investigation_id="task"
    )
    if operation != "list":
        payload["client_call_id"] = "original"

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            return await client.post(
                BASE + "/" + operation,
                json=payload,
                headers={"Authorization": "Bearer test-token"},
            )

    response = asyncio.run(run())
    if change == "export":
        assert response.status_code == 403
        assert response.json() == error_packet("evidence_export_undeclared")
    else:
        assert response.status_code == 404
        assert response.json() == error_packet("receipt_not_visible")
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("change", ["grant", "publication"])
def test_duplicate_dispatch_cannot_reveal_revoked_receipt(
    tmp_path, monkeypatch, change
):
    monkeypatch.setenv("DATA_GATEWAY_DIAGNOSTICS_PATH", str(tmp_path / "calls.jsonl"))
    server = DiagnosticFastMCP("isolated")
    allowed = True
    tool = ("provider", "revision")
    server.investigation_tool = lambda name: tool

    def claim(*args, **kwargs):
        nonlocal allowed, tool
        if change == "grant":
            allowed = False
        else:
            tool = None
        return {"request_id": "secret-request"}

    server.investigation_store = SimpleNamespace(claim=claim)
    meta = Mock()
    meta.model_dump.return_value = {
        "gateway/diagnostics": {"client_call_id": "original"},
        "gateway/investigation": dict(
            contract_version="gateway-investigation/1",
            binding_handle="x" * 43,
            workspace_id="workspace",
            investigation_id="task",
        ),
    }
    monkeypatch.setattr(
        server,
        "get_context",
        lambda: SimpleNamespace(request_context=SimpleNamespace(meta=meta)),
    )
    dispatch = AsyncMock()
    monkeypatch.setattr(FastMCP, "call_tool", dispatch)
    try:
        with access_scope(
            ProviderGrant(frozenset({"provider"}), investigation_subject="agent"),
            validate=lambda: allowed,
        ):
            result = asyncio.run(server.call_tool("tool", {}))
    finally:
        server.diagnostics.close()
    assert result.isError and result.structuredContent == error_packet(
        "receipt_not_visible"
    )
    dispatch.assert_not_awaited()
