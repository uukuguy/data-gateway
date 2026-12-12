"""Verify daily coverage authorization without requiring an external Capstone checkout."""

import asyncio
from contextlib import contextmanager
from unittest.mock import AsyncMock

from mcp.types import CallToolResult, TextContent
import pytest

from data_gateway.provider_access import ProviderGrant, access_scope
from data_gateway.server import create_server, ToolNotAuthorized
from scripts.check_capstone_coverage_grants import (
    PROVIDER,
    check_denial,
    verify_inflight,
)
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


def inflight_events(fault=None):
    events = []

    @contextmanager
    def span(tool, stage=None, parent=None, reason=None):
        identity = str(len(events))
        fields = dict(
            tool=tool,
            stage=stage,
            span_id=identity,
            request_id=parent["request_id"] if parent else identity,
            parent_span_id=parent["span_id"] if parent else None,
        )
        events.append(dict(fields, event="started"))
        yield fields
        events.append(
            dict(
                fields,
                event="finished",
                status="failed" if reason else "ok",
                error_code=reason,
            )
        )

    def cached(tool):
        with span(tool) as request, span(tool, "tool.execute", request) as execute:
            if tool == REPORT:
                for _ in range(2):
                    with span(tool, "cache.decode", execute):
                        pass

    def denied():
        with span(REPORT, reason="authorization_view_changed") as request:
            if fault == "dispatched":
                with span(REPORT, "tool.execute", request):
                    pass
        with span(INDEX, reason="tool_not_authorized"):
            pass

    with span(REPORT) as request, span(REPORT, "tool.execute", request) as execute:
        with span(REPORT, "database.read", execute):
            pass
        if fault != "late_denials":
            denied()
        cached(REPORT)
        cached(INDEX)
        if fault != "missing_second_read":
            with span(REPORT, "database.read", execute):
                pass
        for _ in range(1 if fault == "missing_write" else 2):
            with span(REPORT, "cache.encode", execute):
                pass
    if fault == "late_denials":
        denied()
    with span(REPORT, reason="tool_not_authorized"):
        pass
    cached(REPORT)
    cached(INDEX)
    cached(INDEX)
    return events


def test_inflight_accepts_two_separate_read_phases():
    result = verify_inflight(inflight_events())
    assert result["requests"] == 9 and result["denied_during_scan"] == 2
    assert result["reads_before_change"] == result["reads_after_change"] == 1


@pytest.mark.parametrize(
    "fault", ["dispatched", "late_denials", "missing_second_read", "missing_write"]
)
def test_inflight_rejects_incomplete_or_misordered_trace(fault):
    with pytest.raises(AssertionError):
        verify_inflight(inflight_events(fault))


@pytest.mark.parametrize(
    "field,value",
    [
        ("parent_span_id", "foreign"),
        ("request_id", "foreign"),
        ("span_id", "foreign"),
        ("status", "failed"),
    ],
)
def test_inflight_rejects_broken_read_span(field, value):
    events = inflight_events()
    events[3][field] = value
    with pytest.raises(AssertionError):
        verify_inflight(events)
