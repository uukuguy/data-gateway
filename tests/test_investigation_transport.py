"""A lost native reply and a failure before dispatch have different receipts."""

import asyncio
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from mcp.server.fastmcp import FastMCP

from data_gateway.diagnostic_mcp import DiagnosticFastMCP
from data_gateway.investigation import BindingStore
from data_gateway.mcp_session_pool import ReconnectFailed, SessionLost
from data_gateway.provider_access import ProviderGrant, access_scope


@pytest.mark.parametrize("write_failure", [False, True])
@pytest.mark.parametrize(
    "error, status",
    [
        (SessionLost(True), None),
        (SessionLost(False), "failed"),
        (ReconnectFailed("synthetic connection error"), "failed"),
    ],
)
def test_transport_failure_is_retained_without_replaying(
    tmp_path, monkeypatch, error, status, write_failure
):
    monkeypatch.setenv("DATA_GATEWAY_DIAGNOSTICS_PATH", str(tmp_path / "calls.jsonl"))
    server = DiagnosticFastMCP("isolated")
    store = BindingStore(tmp_path / "ledger.sqlite", "fixture")
    if write_failure:
        monkeypatch.setattr(
            store,
            "finish",
            Mock(side_effect=sqlite3.OperationalError("synthetic write failure")),
        )
    server.investigation_store = store
    server.investigation_tool = lambda name: ("provider", "revision")
    owner = store.bind("reader", "workspace", "study", "key", {"provider"})
    handle = owner["binding_handle"]
    metadata = {
        "gateway/diagnostics": dict(client_call_id="original"),
        "gateway/investigation": dict(
            contract_version="gateway-investigation/1",
            binding_handle=handle,
            workspace_id="workspace",
            investigation_id="study",
        ),
    }
    meta = Mock()
    meta.model_dump.return_value = metadata
    monkeypatch.setattr(
        server,
        "get_context",
        lambda: SimpleNamespace(request_context=SimpleNamespace(meta=meta)),
    )
    call = AsyncMock(side_effect=error)
    monkeypatch.setattr(FastMCP, "call_tool", call)

    async def exercise():
        with access_scope(
            ProviderGrant(frozenset({"provider"}), investigation_subject="reader")
        ):
            with pytest.raises(type(error)):
                await server.call_tool("read", {})
            reply = await server.call_tool("read", {})
            assert (
                reply.isError
                and reply.structuredContent["error"]["code"]
                == "call_already_registered"
            )
            return reply.structuredContent["receipt"]

    try:
        duplicate = asyncio.run(exercise())
    finally:
        server.diagnostics.close()
    call.assert_awaited_once()
    recovered = BindingStore(store.path, "fixture").read(
        "reader", handle, {"provider"}, client_call_id="original"
    )
    assert recovered == duplicate
    if write_failure:
        assert recovered["state"] == "unknown" and recovered["observed_status"] is None
        assert recovered["error_code"] is None and recovered["elapsed_ms"] is None
        assert recovered["automatic_retry"] is False
        return
    assert recovered["error_code"] == error.reason
    assert recovered["state"] == ("unknown" if status is None else "observed")
    assert (
        recovered["observed_status"] == status and recovered["automatic_retry"] is False
    )
    assert recovered["elapsed_ms"] >= 0
