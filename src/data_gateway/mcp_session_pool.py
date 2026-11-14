"""Reuse one upstream MCP session per connection. Reconnect once after a transport failure.

Every call still reads the native tool list and rejects a changed contract or annotation.
A reconnect does not accept a result from the broken session.
"""
import asyncio
import contextvars
import time
from datetime import timedelta

import anyio
from mcp.server.fastmcp.exceptions import ToolError

from .diagnostics import span


def _recoverable(error):
    current = error
    if isinstance(current, BaseExceptionGroup):
        if len(current.exceptions) != 1:
            return False
        current = current.exceptions[0]
    if isinstance(current, ToolError):
        return False
    names = ('ClosedResourceError', 'BrokenResourceError', 'EndOfStream', 'TimeoutError', 'HTTPError', 'McpError', 'OSError')
    return isinstance(current, (TimeoutError, OSError, ConnectionError)) or type(current).__name__ in names


class _Call:
    def __init__(self, item, native_name, arguments, trace, caller_trace, caller_sink):
        self.item = item
        self.native_name = native_name
        self.arguments = arguments
        self.trace = trace
        self.caller_trace = caller_trace
        self.caller_sink = caller_sink
        self.done = anyio.Event()
        self.result = None
        self.error = None
        self.cancelled = False
        self.sent = False
        self.deadline = float("inf")


class _Lane:
    def __init__(self, url, headers, timeout):
        self._url = url
        self._headers = headers
        self._timeout = timeout
        self._send, self._receive = anyio.create_memory_object_stream(8)
        # A fresh context keeps this worker out of the caller's AnyIO cancel scope.
        self._task = asyncio.get_running_loop().create_task(self._serve(), context=contextvars.Context())

    async def request(self, item, native_name, arguments, trace):
        from .diagnostics import capture_caller
        caller_trace, caller_sink = capture_caller()
        call = _Call(item, native_name, arguments, trace, caller_trace, caller_sink)
        call.deadline = min(time.monotonic() + self._timeout, anyio.current_effective_deadline())
        try:
            await self._send.send(call)
            await call.done.wait()
        except BaseException:
            call.cancelled = True
            raise
        if call.error is not None:
            # The worker's frames stay live. Delivering them lets a caller that
            # clears traceback frames close this coroutine on the wrong task.
            raise call.error.with_traceback(None)
        return call.result

    async def close(self):
        try:
            # Embedded clients/tests may close their event loop before the
            # shared pool. Its cancelled worker cannot receive a stop message.
            if self._task.cancelled():
                return
            await self._send.send(None)
            await self._task
        finally:
            await self._send.aclose()
            await self._receive.aclose()

    async def _serve(self):
        from .diagnostics import use_trace
        from .mcp_provider_connection import connect_mcp_provider
        owner_cm = None
        owner = None

        async def ensure():
            nonlocal owner_cm, owner
            if owner is None:
                owner_cm = connect_mcp_provider(self._url, headers=self._headers, timeout=self._timeout)
                owner = await owner_cm.__aenter__()

        async def drop():
            nonlocal owner_cm, owner
            closing = owner_cm
            owner_cm = None
            owner = None
            if closing is None:
                return
            try:
                # The connection owns AnyIO task groups entered on this task.
                # A new cancel scope around __aexit__ breaks their stack order
                # and can leave the lane cancelled during reconnection.
                await closing.__aexit__(None, None, None)
            except Exception:
                pass

        try:
            while True:
                call = await self._receive.receive()
                if call is None:
                    break
                if call.cancelled or time.monotonic() >= call.deadline:
                    call.error = ToolError("MCP request expired before execution")
                    call.done.set()
                    continue
                retried = False
                answered = False
                while True:
                    try:
                        await ensure()
                        if call.cancelled or time.monotonic() >= call.deadline:
                            raise ToolError("MCP request expired before execution")
                        with use_trace(call.caller_trace, call.caller_sink):
                            call.result = await _invoke(owner, call, self._timeout)
                        break
                    except ToolError as exc:
                        call.error = exc
                        break
                    except Exception as exc:
                        if not _recoverable(exc):
                            call.error = exc
                            break
                        if call.sent:
                            call.error = ToolError("MCP execution outcome is unknown; request was not replayed")
                            call.done.set()
                            answered = True
                            await drop()
                            break
                        if retried:
                            call.error = ToolError('MCP connection failed after one reconnect')
                            call.done.set()
                            answered = True
                            await drop()
                            break
                        retried = True
                        await drop()
                if not answered:
                    call.done.set()
        finally:
            await drop()


async def _invoke(owner, call, timeout):
    cursor = None
    seen = set()
    selected = None
    count = 0
    for _ in range(32):
        page = await owner.session.list_tools(cursor=cursor)
        count += len(page.tools)
        if count > 2048:
            raise ToolError('Upstream tool catalog exceeds limit')
        for tool in page.tools:
            if tool.name == call.native_name:
                if selected is not None:
                    raise ToolError('Duplicate native MCP tool')
                selected = tool
        cursor = page.nextCursor
        if not cursor:
            break
        if cursor in seen:
            raise ToolError('Repeated upstream discovery cursor')
        seen.add(cursor)
    else:
        raise ToolError('Upstream discovery page limit exceeded')
    if selected is None:
        raise ToolError('Registered native MCP tool no longer exists')
    from .mcp_adaptation import matches_native, adapt_result
    if not matches_native(selected.model_dump(mode='json', exclude_none=True), call.item):
        raise ToolError('Native MCP contract changed; review registration before calling')
    with span('upstream.mcp') as observation:
        observation.update(native_tool=call.native_name)
        if call.cancelled or time.monotonic() >= call.deadline:
            raise ToolError('MCP request expired before execution')
        call.sent = True
        response = await owner.session.call_tool(
            call.native_name, call.arguments, read_timeout_seconds=timedelta(seconds=min(timeout, call.deadline - time.monotonic())),
            meta={'gateway/diagnostics': call.trace})
        return adapt_result(response, call.item)


class MCPSessionPool:
    def __init__(self):
        self._lanes = {}
        self._guard = anyio.Lock()

    async def invoke(self, url, headers, timeout, item, native_name, arguments, trace):
        key = (url, tuple(sorted(headers.items())), timeout)
        async with self._guard:
            lane = self._lanes.get(key)
            if lane is None or lane._task.done():
                lane = _Lane(url, dict(headers), timeout)
                self._lanes[key] = lane
        return await lane.request(item, native_name, arguments, trace)

    async def aclose(self):
        async with self._guard:
            lanes = list(self._lanes.values())
            self._lanes.clear()
        for lane in lanes:
            await lane.close()


POOL = MCPSessionPool()
