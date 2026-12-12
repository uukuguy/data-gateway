"""Verify daily coverage authorization without requiring an external Capstone checkout."""

import asyncio
from unittest.mock import AsyncMock

from mcp.types import CallToolResult, TextContent
import pytest

from data_gateway.provider_access import ProviderGrant, access_scope
from data_gateway.server import create_server, ToolNotAuthorized
from scripts.check_capstone_coverage_grants import PROVIDER, check_denial
from scripts.check_capstone_observations import (
    START,
    END,
    REPORT,
    INDEX,
    discover_metric,
    fixture,
    matches,
)


def test_coverage_grants_at_dispatch(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_GATEWAY_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("DATA_GATEWAY_ACCESS_FILE", raising=False)
    server = create_server(fixture(tmp_path))
    allowed = ProviderGrant(frozenset({PROVIDER}))
    limited = ProviderGrant(frozenset({"unrelated"}))

    async def call(tool, **args):
        reply = await server.call_tool(tool, args)
        assert reply.structuredContent["status"] == "ok"
        return reply.structuredContent["data"]

    async def exercise():
        with access_scope(allowed, principal="owner"):
            ref = await discover_metric(call)
            request = dict(
                queries=[dict(metric_ref=ref)], start_time=START, end_time=END
            )
            initial = await call(REPORT, **request, cache_mode="refresh")
        with access_scope(allowed, principal="reader"):
            page = await call(INDEX, metric_ref=ref, limit=1)
            assert matches(initial["items"][0], page["entries"][0])
            continuation = dict(
                metric_ref=ref, limit=1, offset=1, expected_index_ref=page["index_ref"]
            )
        with access_scope(limited, principal="reader"), monkeypatch.context() as patch:
            dispatch = AsyncMock(side_effect=AssertionError("unexpected dispatch"))
            patch.setattr(server.toolset_runtime, "call", dispatch)
            assert not {REPORT, INDEX} & {t.name for t in await server.list_tools()}
            for mode in ("use", "refresh", "bypass"):
                with pytest.raises(ToolNotAuthorized):
                    await call(REPORT, **request, cache_mode=mode)
            for args in ({}, continuation):
                with pytest.raises(ToolNotAuthorized):
                    await call(INDEX, **args)
            dispatch.assert_not_called()
        with access_scope(allowed, principal="reader"):
            tail = await call(INDEX, **continuation)
            assert matches(initial["items"][1], tail["entries"][0])
            cached = await call(REPORT, **request)
            assert all(
                y["cache_hit"] and matches(x, y)
                for x, y in zip(initial["items"], cached["items"], strict=True)
            )

    asyncio.run(exercise())


@pytest.mark.parametrize("bound", [False, True])
def test_denial_must_be_specific_and_omit_evidence(bound):
    packet = CallToolResult(
        isError=True,
        content=[TextContent(type="text", text="Tool not authorized")],
        structuredContent=dict(
            executed=False, error=dict(code="authorization_view_changed")
        )
        if bound
        else None,
    )
    check_denial(packet, ["sensitive-ref"], bound=bound)
    packet.content[0].text += " sensitive-ref"
    with pytest.raises(AssertionError):
        check_denial(packet, ["sensitive-ref"], bound=bound)
    packet.content[0].text = "unrelated failure"
    if bound:
        packet.structuredContent["error"]["code"] = "invalid_request"
    with pytest.raises(AssertionError):
        check_denial(packet, ["sensitive-ref"], bound=bound)
