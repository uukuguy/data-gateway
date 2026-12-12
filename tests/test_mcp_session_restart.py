"""Exercise an actual dropped HTTP listener, including a reused SDK session."""

import asyncio
from contextlib import asynccontextmanager
import socket
import json
from types import SimpleNamespace
from unittest.mock import patch

import anyio
import pytest
import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from data_gateway.mcp_session_pool import MCPSessionPool
from data_gateway.diagnostics import Diagnostics, span


@asynccontextmanager
async def listener(port, calls):
    native = FastMCP("restart", stateless_http=True, json_response=True)

    @native.tool()
    async def echo(value: str) -> str:
        calls.append(value)
        return value

    (tool,) = await native.list_tools()
    item = dict(
        input_schema=tool.inputSchema, output_schema=tool.outputSchema, annotations={}
    )
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        sock.listen()
        server = uvicorn.Server(
            uvicorn.Config(
                native.streamable_http_app(),
                log_level="error",
                timeout_graceful_shutdown=1,
            )
        )
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            with anyio.fail_after(10):
                while not server.started:
                    await anyio.sleep(0.01)
            yield sock.getsockname()[1], item
        finally:
            server.should_exit = True
            await task


@pytest.mark.parametrize(
    ("ttl", "reason"),
    [("0", "mcp_session_lost_before_dispatch"), ("120", "mcp_execution_unknown")],
)
def test_stopped_listener_fails_before_outer_deadline_and_next_request_recovers(
    tmp_path, monkeypatch, ttl, reason
):
    monkeypatch.setenv("DATA_GATEWAY_UPSTREAM_CATALOG_CACHE_SECONDS", ttl)

    async def run():
        calls = []
        pool = MCPSessionPool()

        async def invoke(value):
            return await pool.invoke(
                f"http://127.0.0.1:{port}/mcp",
                {},
                10,
                item,
                "echo",
                {"value": value},
                {},
            )

        try:
            async with listener(0, calls) as (port, item):
                await invoke("warm")
            path = tmp_path / "calls.jsonl"
            sink = Diagnostics(path)
            try:
                with anyio.fail_after(4), pytest.raises(ToolError) as failure:
                    with sink.call("echo"), span("tool.execute"):
                        await invoke("offline")
                assert failure.value.reason == reason
            finally:
                sink.close()
            events = [json.loads(line) for line in path.read_text().splitlines()]
            levels = [None, "tool.execute"]
            if ttl != "0":
                levels.append("upstream.mcp")
            assert [event.get("stage") for event in events] == levels + levels[::-1]
            assert [event["span_id"] for event in events[: len(levels)]] == [
                event["span_id"] for event in reversed(events[len(levels) :])
            ]
            assert all(event["error_code"] == reason for event in events[-2:])
            assert "offline" not in path.read_text()
            async with listener(port, calls):
                await invoke("restored")
            assert calls == ["warm", "restored"]
        finally:
            await pool.aclose()

    asyncio.run(run())


def test_lost_worker_wakes_queued_and_blocked_senders_without_replay():
    async def run():
        pool = MCPSessionPool()
        started = asyncio.Event()
        sent = []

        @asynccontextmanager
        async def connect(*args, **kwargs):
            yield SimpleNamespace()

        async def execute(owner, call, timeout, lane):
            call.sent = True
            sent.append(call.native_name)
            started.set()
            await asyncio.Event().wait()

        async def request(index):
            with pytest.raises(ToolError) as failure:
                await pool.invoke("http://fake", {}, 10, {}, str(index), {}, {})
            return failure.value.reason

        with (
            patch("data_gateway.mcp_provider_connection.connect_mcp_provider", connect),
            patch("data_gateway.mcp_session_pool._invoke", execute),
        ):
            try:
                with anyio.fail_after(3):
                    first = asyncio.create_task(request(0))
                    await started.wait()
                    queued = [asyncio.create_task(request(i)) for i in range(1, 13)]
                    (lane,) = pool._lanes.values()
                    while lane._inflight < 13:
                        await asyncio.sleep(0)
                    lane._task.cancel()
                    assert await first == "mcp_execution_unknown"
                    assert (
                        await asyncio.gather(*queued)
                        == ["mcp_session_lost_before_dispatch"] * 12
                    )
                    assert not lane._pending and not lane._inflight
                    assert sent == ["0"]
            finally:
                await pool.aclose()

    asyncio.run(run())


def test_cold_connection_to_unavailable_listener():
    async def run():
        pool = MCPSessionPool()
        try:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            with anyio.fail_after(4), pytest.raises(ToolError) as failure:
                await pool.invoke(
                    f"http://127.0.0.1:{port}/mcp", {}, 10, {}, "echo", {}, {}
                )
            assert failure.value.reason == "mcp_connect_failed"
        finally:
            await pool.aclose()

    asyncio.run(run())
