"""Reuse one upstream MCP session per connection. Reconnect once after a transport failure.

Every call still reads the native tool list and rejects a changed contract or annotation.
A reconnect does not accept a result from the broken session.
"""
import asyncio
import contextvars
import logging
import os
import time
from datetime import timedelta

import anyio
import httpx
from mcp.server.fastmcp.exceptions import ToolError

from .diagnostics import span
from .provider_access import grant_valid


publication_valid = contextvars.ContextVar("mcp_publication_valid", default=None)


class DispatchRejected(ToolError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__("Access or publication changed before dispatch. Refresh the authorized catalog.")


def _recoverable(error):
    current = error
    while isinstance(current, BaseExceptionGroup):
        if len(current.exceptions) != 1:
            return False
        current = current.exceptions[0]
    if isinstance(current, ToolError):
        return False
    names = ('ClosedResourceError', 'BrokenResourceError', 'EndOfStream', 'TimeoutError', 'HTTPError', 'McpError', 'OSError')
    return isinstance(current, (TimeoutError, OSError, ConnectionError, httpx.TransportError)) or type(current).__name__ in names


class ReconnectFailed(ToolError):
    reason = "mcp_connect_failed"


class SessionLost(ToolError):
    def __init__(self, sent):
        if sent:
            self.reason = "mcp_execution_unknown"
            super().__init__("MCP execution outcome is unknown; request was not replayed")
        else:
            self.reason = "mcp_session_lost_before_dispatch"
            super().__init__("MCP session ended before tool execution")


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
        # The lane runs in a fresh context. Bind only this caller's validators.
        self.grant_valid = grant_valid.get()
        self.publication_valid = publication_valid.get()
        self.sent = False
        self.deadline = float("inf")

    def check_access(self):
        if self.grant_valid is not None and not self.grant_valid():
            raise DispatchRejected("authorization_view_changed")
        if self.publication_valid is not None and not self.publication_valid():
            raise DispatchRejected("publication_changed")


class _Lane:
    def __init__(self, url, headers, timeout, *, catalog_ttl=0.0):
        self._url = url
        self._headers = headers
        self._timeout = timeout
        self._catalog_ttl = catalog_ttl
        self._catalog_cache = None
        self._catalog_at = 0.0
        self.last_used = time.monotonic()
        self._inflight = 0
        self._pending = set()
        self._send, self._receive = anyio.create_memory_object_stream(8)
        # A fresh context keeps this worker out of the caller's AnyIO cancel scope.
        self._task = asyncio.get_running_loop().create_task(self._serve(), context=contextvars.Context())
        self._task.add_done_callback(self._worker_finished)

    def _worker_finished(self, task):
        # Transport task groups can cancel their owner while it is awaiting
        # tools/list or tools/call. Wake both queued callers and blocked senders.
        self._receive.close()
        for call in self._pending:
            if not call.done.is_set():
                call.error = SessionLost(call.sent)
                call.done.set()
        if not task.cancelled() and (error := task.exception()) is not None:
            logging.getLogger(__name__).error("MCP session worker exited: %s", type(error).__name__)

    async def request(self, item, native_name, arguments, trace):
        from .diagnostics import capture_caller
        self.last_used = time.monotonic()
        self._inflight += 1
        caller_trace, caller_sink = capture_caller()
        call = _Call(item, native_name, arguments, trace, caller_trace, caller_sink)
        call.deadline = min(time.monotonic() + self._timeout, anyio.current_effective_deadline())
        self._pending.add(call)
        try:
            try:
                await self._send.send(call)
            except (anyio.BrokenResourceError, anyio.ClosedResourceError):
                raise SessionLost(call.sent) from None
            await call.done.wait()
        except BaseException:
            call.cancelled = True
            raise
        finally:
            self._pending.discard(call)
            self._inflight -= 1
            self.last_used = time.monotonic()
        if call.error is not None:
            # The worker's frames stay live. Delivering them lets a caller that
            # clears traceback frames close this coroutine on the wrong task.
            raise call.error.with_traceback(None)
        return call.result

    async def close(self):
        try:
            # Embedded clients/tests may close their event loop before the
            # shared pool. Its cancelled worker cannot receive a stop message.
            if self._task.done():
                return
            try:
                await self._send.send(None)
            except (anyio.BrokenResourceError, anyio.ClosedResourceError):
                return
            await asyncio.wait({self._task})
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
            self._catalog_cache = None
            self._catalog_at = 0.0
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
                        if call.cancelled or time.monotonic() >= call.deadline:
                            raise ToolError("MCP request expired before execution")
                        call.check_access()
                        await ensure()
                        if call.cancelled or time.monotonic() >= call.deadline:
                            raise ToolError("MCP request expired before execution")
                        with use_trace(call.caller_trace, call.caller_sink):
                            call.result = await _invoke(owner, call, self._timeout, lane=self)
                        break
                    except ToolError as exc:
                        call.error = exc
                        break
                    except Exception as exc:
                        if not _recoverable(exc):
                            call.error = exc
                            break
                        if call.sent:
                            call.error = SessionLost(True)
                            call.done.set()
                            answered = True
                            await drop()
                            break
                        if retried:
                            call.error = ReconnectFailed('MCP connection failed after one reconnect')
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


async def _invoke(owner, call, timeout, *, lane=None):
    now = time.monotonic()
    selected = None
    if lane is not None and lane._catalog_ttl > 0 and lane._catalog_cache is not None and now - lane._catalog_at < lane._catalog_ttl:
        selected = lane._catalog_cache.get(call.native_name)
    else:
        cursor = None
        seen = set()
        catalog = {}
        count = 0
        for _ in range(32):
            call.check_access()
            page = await owner.session.list_tools(cursor=cursor)
            count += len(page.tools)
            if count > 2048:
                raise ToolError('Upstream tool catalog exceeds limit')
            for tool in page.tools:
                if tool.name in catalog:
                    raise ToolError('Duplicate native MCP tool')
                catalog[tool.name] = tool
            cursor = page.nextCursor
            if not cursor:
                break
            if cursor in seen:
                raise ToolError('Repeated upstream discovery cursor')
            seen.add(cursor)
        else:
            raise ToolError('Upstream discovery page limit exceeded')
        if lane is not None and lane._catalog_ttl > 0:
            lane._catalog_cache = catalog
            lane._catalog_at = now
        selected = catalog.get(call.native_name)
    if selected is None:
        raise ToolError('Registered native MCP tool no longer exists')
    from .mcp_adaptation import matches_native, adapt_result
    if not matches_native(selected.model_dump(mode='json', exclude_none=True), call.item):
        raise ToolError('Native MCP contract changed; review registration before calling')
    call.check_access()
    with span('upstream.mcp') as observation:
        observation.update(native_tool=call.native_name)
        if call.cancelled or time.monotonic() >= call.deadline:
            raise ToolError('MCP request expired before execution')
        call.sent = True
        response = await owner.session.call_tool(
            call.native_name, call.arguments, read_timeout_seconds=timedelta(seconds=min(timeout, call.deadline - time.monotonic())),
            meta={'gateway/diagnostics': call.trace})
        return adapt_result(response, call.item)


def _configured_catalog_ttl():
    raw = os.getenv('DATA_GATEWAY_UPSTREAM_CATALOG_CACHE_SECONDS', '0')
    try:
        value = float(raw)
        return value if value > 0 else 0.0
    except ValueError:
        return 0.0


class MCPSessionPool:
    def __init__(self, *, max_lanes=64, idle_ttl=600.0):
        self._lanes = {}
        self._guard = anyio.Lock()
        self.max_lanes = max(1, max_lanes)
        self.idle_ttl = max(0.0, idle_ttl)

    async def invoke(self, url, headers, timeout, item, native_name, arguments, trace):
        key = (url, tuple(sorted(headers.items())), timeout)
        evicted = []
        now = time.monotonic()
        async with self._guard:
            for existing_key, existing_lane in list(self._lanes.items()):
                if existing_lane._task.done():
                    evicted.append(self._lanes.pop(existing_key))
                elif existing_key != key and existing_lane._inflight == 0 and self.idle_ttl > 0 and now - existing_lane.last_used > self.idle_ttl:
                    evicted.append(self._lanes.pop(existing_key))
            lane = self._lanes.get(key)
            if lane is None or lane._task.done():
                while len(self._lanes) >= self.max_lanes:
                    idle_candidates = [(k, candidate) for k, candidate in self._lanes.items() if candidate._inflight == 0]
                    if not idle_candidates:
                        raise ToolError("Upstream MCP session pool is at capacity")
                    oldest_key, _ = min(idle_candidates, key=lambda pair: pair[1].last_used)
                    evicted.append(self._lanes.pop(oldest_key))
            for dead in evicted:
                try:
                    await dead.close()
                except Exception:
                    pass
            if lane is None or lane._task.done():
                lane = _Lane(url, dict(headers), timeout, catalog_ttl=_configured_catalog_ttl())
                self._lanes[key] = lane
        return await lane.request(item, native_name, arguments, trace)

    async def aclose(self):
        async with self._guard:
            lanes = list(self._lanes.values())
            self._lanes.clear()
        for lane in lanes:
            await lane.close()


POOL = MCPSessionPool()
