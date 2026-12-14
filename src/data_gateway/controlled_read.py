"""Pinned read dependencies for trusted local providers.

The host owns the request scope. A client supplies business inputs only.
"""

from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
import re
from types import MappingProxyType

from .platform_execution import _active, dispatch, invoke_registered
from .progressive_discovery import fingerprint
from .toolset_runtime import response_value


@dataclass(frozen=True)
class ReadBinding:
    name: str
    provider_id: str
    revision: str

    def __post_init__(self):
        if (
            not self.name
            or not self.provider_id
            or not re.fullmatch("[0-9a-f]{64}", self.revision)
        ):
            raise ValueError(
                "Expected an exact read dependency and tool contract revision"
            )


_request = ContextVar("controlled_read_request", default=None)


def composed_read(binding: ReadBinding):
    """Inject a single bound read callback as the first positional argument."""
    if not isinstance(binding, ReadBinding):
        raise TypeError("Missing read binding")

    return _decorate(binding)


def composed_reads(**bindings: ReadBinding):
    """Inject read(alias, arguments). All declared dependencies are mandatory."""
    if not bindings or not all(
        alias.isidentifier() and isinstance(binding, ReadBinding)
        for alias, binding in bindings.items()
    ):
        raise ValueError("Expected named read bindings")
    return _decorate(MappingProxyType(bindings))


def _decorate(dependencies):
    def decorate(function):
        @wraps(function)
        async def handler(**arguments):
            request = _request.get()
            if request is None or request.handler is not handler or request.used:
                raise RuntimeError("Missing controlled read context")
            request.used = True
            if isinstance(dependencies, ReadBinding):
                return await function(request.read, **arguments)
            packet = await function(request.read_named, **arguments)
            return request.with_evidence(packet)

        if isinstance(dependencies, ReadBinding):
            handler.controlled_read_v1 = dependencies
        else:
            handler.controlled_reads = dependencies
        return handler

    return decorate


def read_bindings(tool):
    handler = getattr(tool, "handler", None)
    named = getattr(handler, "controlled_reads", None)
    if isinstance(named, MappingProxyType):
        return named
    single = getattr(handler, "controlled_read_v1", None)
    return {"source": single} if isinstance(single, ReadBinding) else {}


def is_composed(tool):
    return bool(read_bindings(tool))


def binding_contract(tool):
    from .bus_access_binding import bus_access_binding_contract

    bus_contract = bus_access_binding_contract(tool)
    bindings = read_bindings(tool)
    if not bindings:
        return bus_contract
    key = (
        "controlled_reads"
        if hasattr(tool.handler, "controlled_reads")
        else "controlled_read_v1"
    )
    contract = {key: {alias: vars(binding).copy() for alias, binding in bindings.items()}}
    contract.update(bus_contract)
    return contract


def valid_parent(tool):
    return tool.definition.execution.kind == "local" and _read_only(tool)


def dependency_failure(binding, child, entry):
    if is_composed(child) or not _read_only(child):
        return "invalid_read_dependency"
    if (
        (child.provider_metadata or {}).get("provider_id") != binding.provider_id
        or not entry
        or entry["provider_id"] != binding.provider_id
        or entry["tool_contract_revision"] != binding.revision
    ):
        return "source_contract_changed"
    return None


def _read_only(tool):
    effects = tool.annotations
    return (
        effects is not None
        and effects.readOnlyHint is True
        and effects.destructiveHint is False
        and effects.openWorldHint is False
    )


class _Request:
    def __init__(self, manager, runtime, parent):
        self.manager = manager
        self.runtime = runtime
        self.parent = parent
        self.handler = runtime.tools[parent].handler
        self.named = hasattr(self.handler, "controlled_reads")
        self.bindings = read_bindings(runtime.tools[parent])
        self.steps = []
        self.reading = False
        self.used = False
        self.execution = None

    async def call_tool(self, name, arguments):
        self.execution = execution = _active.get()
        token = _request.set(self)
        try:
            execution.check(name)
            parent = self.runtime.tools[name]
            if not valid_parent(parent):
                execution.reject("invalid_composition")
            if self.named:
                self.preflight()
            response = await self.runtime.call(name, arguments)
            execution.check(name)
            if self.named:
                self.preflight()
            return response
        finally:
            self.execution = None
            _request.reset(token)

    def preflight(self):
        execution = self.execution
        execution.check(self.parent)
        for binding in self.bindings.values():
            execution.check(binding.name)
        entries = {
            row["name"]: row
            for row in self.manager.dispatch_snapshot().entries.values()
        }
        for binding in self.bindings.values():
            reason = dependency_failure(
                binding, self.runtime.tools[binding.name], entries.get(binding.name)
            )
            if reason:
                execution.reject(reason)

    def check_scope(self):
        if (
            self.execution is None
            or _active.get() is not self.execution
            or _request.get() is not self
        ):
            raise RuntimeError("Read outside its request")

    async def read(self, arguments):
        self.check_scope()
        return await self._invoke(self.bindings["source"], arguments)

    async def read_named(self, alias, arguments):
        self.check_scope()
        if not isinstance(alias, str) or alias not in self.bindings:
            self.execution.reject("invalid_read_dependency")
        if self.reading:
            self.execution.reject("concurrent_controlled_read")
        execution = self.execution
        self.reading = True
        try:
            binding = self.bindings[alias]
            packet = await self._invoke(binding, arguments)
            status = packet.get("status")
            if status not in ("ok", "partial", "unavailable", "error"):
                self.execution.reject("source_read_failed")
            self.steps.append(
                {
                    "step": len(self.steps) + 1,
                    "alias": alias,
                    "name": binding.name,
                    "provider_id": binding.provider_id,
                    "tool_contract_revision": binding.revision,
                    "status": status,
                    "response_sha256": fingerprint(packet),
                }
            )
            return packet
        except Exception:
            if not execution.failure:
                execution.reject("source_read_failed")
            raise
        finally:
            self.reading = False

    def with_evidence(self, packet):
        self.execution.check(self.parent)
        if self.reading or not isinstance(packet, dict):
            self.execution.reject("invalid_composition")
        if packet.get("status") == "ok" and (
            {step["alias"] for step in self.steps} != self.bindings.keys()
            or any(step["status"] != "ok" for step in self.steps)
        ):
            self.execution.reject("source_read_incomplete")
        provenance = dict(packet.get("provenance") or {})
        provenance["controlled_reads"] = list(self.steps)
        return {**packet, "provenance": provenance}

    async def _invoke(self, binding, arguments):
        execution = self.execution
        self.preflight()
        response = await invoke_registered(
            lambda: self.manager.runtime, binding.name, arguments
        )
        if self.execution is not execution:
            raise RuntimeError("Read outlived its request")
        if getattr(response, "isError", False) or not isinstance(
            response_value(response), dict
        ):
            execution.reject("source_read_failed")
        return response_value(response)


async def dispatch_composed(manager, runtime, name, arguments, *, limits=None):
    request = _Request(manager, runtime, name)
    return await dispatch(
        request, runtime, lambda: manager.runtime, name, arguments, {}, limits=limits
    )
