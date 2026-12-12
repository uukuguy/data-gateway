"""A shared upstream lane must validate the waiting caller, even on catalog hits."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from mcp.types import Tool

from data_gateway.mcp_session_pool import (
    MCPSessionPool,
    DispatchRejected,
    publication_valid,
)
from data_gateway.provider_access import access_scope


@pytest.mark.parametrize("publication", [False, True])
@pytest.mark.parametrize("phase", ["queue", "list", "cache", "reconnect"])
def test_dispatch_rechecks_original_caller(monkeypatch, publication, phase):
    async def run():
        tool = Tool(name="echo", inputSchema={"type": "object", "properties": {}})
        item = dict(input_schema=tool.inputSchema, output_schema=None, annotations={})
        valid = True
        calls = []
        catalogs = []
        attempts = []
        started = asyncio.Event()
        release = asyncio.Event()

        class Session:
            async def list_tools(self, **kwargs):
                nonlocal valid
                catalogs.append(1)
                if phase == "list" and len(catalogs) == 2:
                    valid = False
                if phase == "reconnect" and len(catalogs) == 2:
                    valid = False
                    raise ConnectionError()
                return SimpleNamespace(tools=[tool], nextCursor=None)

            async def call_tool(self, name, args, **kwargs):
                calls.append(args["value"])
                started.set()
                await release.wait()
                return args

        @asynccontextmanager
        async def connect(*args, **kwargs):
            attempts.append(1)
            yield SimpleNamespace(session=Session())

        monkeypatch.setattr(
            "data_gateway.mcp_provider_connection.connect_mcp_provider", connect
        )
        monkeypatch.setattr(
            "data_gateway.mcp_adaptation.adapt_result", lambda output, _: output
        )
        monkeypatch.setenv(
            "DATA_GATEWAY_UPSTREAM_CATALOG_CACHE_SECONDS",
            "120" if phase == "cache" else "0",
        )
        pool = MCPSessionPool()

        async def invoke(value):
            return await pool.invoke(
                "http://local", {}, 5, item, "echo", {"value": value}, {}
            )

        try:
            async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
                first = tasks.create_task(invoke("first"))
                await started.wait()

                async def blocked():
                    with pytest.raises(DispatchRejected) as error:
                        await invoke("old")
                    assert error.value.reason == (
                        "publication_changed"
                        if publication
                        else "authorization_view_changed"
                    )

                token = publication_valid.set(lambda: not publication or valid)
                try:
                    with access_scope(None, validate=lambda: publication or valid):
                        tasks.create_task(blocked())
                finally:
                    publication_valid.reset(token)
                (lane,) = pool._lanes.values()
                while not lane._receive.statistics().current_buffer_used:
                    await asyncio.sleep(0)
                if phase in {"queue", "cache"}:
                    valid = False
                release.set()
            assert first.result() == {"value": "first"}
            assert len(attempts) == 1
            assert len(catalogs) == (1 if phase in {"queue", "cache"} else 2)
            assert await invoke("fresh") == {"value": "fresh"}
            assert calls == ["first", "fresh"]
        finally:
            release.set()
            await pool.aclose()

    asyncio.run(run())
