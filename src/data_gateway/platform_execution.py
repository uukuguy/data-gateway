"""Request-scoped execution of authorized, registered operations by platform tools."""
from contextvars import ContextVar
from dataclasses import dataclass, field
import asyncio
import json
from threading import Lock

import anyio

from .contracts import gap, result
from .diagnostics import span
from .execution_budget import checkpoint, remaining_timeout, request_budget
from .provider_access import current_grant, grant_still_valid
from .source_errors import SourceError
from .toolset_runtime import as_result, response_value

_active = ContextVar("platform_execution", default=None)


@dataclass(frozen=True)
class Limits:
    children: int = 64
    source_calls: int = 512
    rows: int = 100_000
    bytes: int = 16 << 20


@dataclass
class Execution:
    runtime: object
    latest: object
    limits: Limits = field(default_factory=Limits)
    grant: object = field(default_factory=current_grant.get)
    counts: dict = field(default_factory=lambda: dict(children=0, source_calls=0, rows=0, bytes=0))
    failure: str | None = None
    recovery: dict = field(default_factory=dict)
    bindings: dict = field(default_factory=dict)
    lock: Lock = field(default_factory=Lock)

    def reject(self, reason):
        self.failure = reason
        raise SourceError(reason, "Platform execution stopped")

    def check(self, name=None):
        try:
            checkpoint()
        except SourceError as error:
            self.reject(error.reason)
        if self.failure:
            self.reject(self.failure)
        if not grant_still_valid():
            self.reject("authorization_view_changed")
        if self.runtime is not self.latest() or self.grant != current_grant.get():
            self.reject("publication_changed")
        if name is not None and (name not in self.runtime.published or
                                 self.grant and not self.grant.allows(self.runtime.tools[name])):
            self.reject("source_not_authorized")

    def charge(self, **usage):
        self.check()
        with self.lock:
            for key, delta in usage.items():
                if self.counts[key] + delta > getattr(self.limits, key):
                    self.reject(f"platform_{key}_exhausted")
            for key, delta in usage.items():
                self.counts[key] += delta

    def account(self, packet):
        data = (packet.get("data") or {}) if isinstance(packet, dict) else {}
        rows = sum(len(data[key]) for key in ("rows", "points", "objects", "metrics", "views", "sources")
                   if isinstance(data, dict) and isinstance(data.get(key), list))
        self.charge(rows=rows, bytes=len(json.dumps(packet, ensure_ascii=False).encode()))

    def bind(self, key, revision):
        self.check()
        with self.lock:
            if self.bindings.setdefault(key, revision) != revision:
                self.reject("source_binding_changed")


def retain_recovery(plan_ref, status_action):
    """Keep a safe lookup handle if an inline read reaches its outer budget."""
    if execution := _active.get():
        execution.recovery = {"plan_ref": plan_ref, "next_action": status_action}


def source_read():
    """Charge native I/O independently of the number of registered tool calls."""
    if execution := _active.get():
        execution.charge(source_calls=1)


def bind_source(key, revision):
    if execution := _active.get():
        execution.bind(key, revision)


async def invoke_registered(get_runtime, name, arguments):
    execution = _active.get()
    if not execution:
        raise ValueError("缺少平台请求上下文")
    if get_runtime() is not execution.runtime:
        execution.reject("publication_changed")
    execution.check(name)
    execution.charge(children=1)
    with span("platform.child") as info:
        info["child_tool"] = name
        response = await execution.runtime.call(name, arguments)
        execution.check(name)
        packet = response_value(response)
        if isinstance(packet, dict) and packet.get("status") in {"unavailable", "partial", "error"}:
            info["status"] = packet["status"]
        execution.account(packet)
        return response


async def bounded_map(items, read, *, concurrency=4):
    """Bound independent lookups and drain each batch before returning or raising."""
    values = []
    for start in range(0, len(items), concurrency):
        batch = await asyncio.gather(*(read(item) for item in items[start:start+concurrency]),
                                     return_exceptions=True)
        for output in batch:
            if isinstance(output, BaseException):
                raise output
            values.append(output)
    return values


async def local_read(function, **arguments):
    execution = _active.get()
    if execution:
        execution.charge(children=1)
    with span("platform.lookup") as info:
        info["child_tool"] = function.__name__
        packet = response_value(await function(**arguments))
        if packet["status"] in {"unavailable", "partial", "error"}:
            info["status"] = packet["status"]
        if execution:
            execution.account(packet)
        return packet


async def dispatch(platform, runtime, latest, name, arguments, options, *, limits=None):
    execution = Execution(runtime, latest, limits or Limits())
    token = _active.set(execution)
    try:
        with span("platform.execution") as info, request_budget(runtime.max_seconds):
            try:
                with anyio.fail_after(remaining_timeout(runtime.max_seconds)):
                    response = await platform.call_tool(name, arguments, **options)
                    execution.check()
                    packet = response_value(response)
                    if isinstance(packet, dict) and len(json.dumps(packet, ensure_ascii=False).encode()) > execution.limits.bytes:
                        execution.reject("platform_bytes_exhausted")
                    return response
            except TimeoutError:
                reason = "query_timeout"
            except SourceError as exc:
                reason = exc.reason
            except Exception:
                # FastMCP wraps handler exceptions. Only translate our own stop signals.
                if execution.failure is None:
                    raise
                reason = execution.failure
            finally:
                info.update(execution.counts)
            info.update(status="partial", error_code=reason)
            scope = {key: arguments[key] for key in ("queries", "names", "offset", "page_index", "start_time", "end_time")
                     if key in (arguments or {})}
            if isinstance(scope.get("queries"), list) and all(isinstance(word, str) for word in scope["queries"]):
                scope["query_hits"] = [{"query": word, "returned": 0, "next_offset": scope.get("offset", 0)}
                                       for word in dict.fromkeys(scope["queries"])]
            return as_result(result("partial", {"complete": False, "usage": execution.counts,
                "unfinished_scope": scope, "source_outcome_verified": False, **execution.recovery},
                gaps=[gap(reason, "查询未完成，请核对已派发任务，缩小范围或重新发现来源后继续。")]))
    finally:
        _active.reset(token)
