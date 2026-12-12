"""Version 1: one pinned read dependency for a trusted local provider.

The host owns the request scope. A client supplies business inputs only.
"""

from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
import re

from .platform_execution import _active, dispatch, invoke_registered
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

    def decorate(function):
        @wraps(function)
        async def handler(**arguments):
            request = _request.get()
            if request is None or request.handler is not handler or request.used:
                raise RuntimeError("Missing controlled read context")
            request.used = True
            return await function(request.read, **arguments)

        handler.controlled_read_v1 = binding
        return handler

    return decorate


def is_composed(tool):
    return isinstance(
        getattr(getattr(tool, "handler", None), "controlled_read_v1", None), ReadBinding
    )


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
        self.binding = self.handler.controlled_read_v1
        self.used = False
        self.execution = None

    async def call_tool(self, name, arguments):
        self.execution = execution = _active.get()
        token = _request.set(self)
        try:
            execution.check(name)
            parent = self.runtime.tools[name]
            if parent.definition.execution.kind != "local" or not _read_only(parent):
                execution.reject("invalid_composition")
            response = await self.runtime.call(name, arguments)
            execution.check(name)
            return response
        finally:
            self.execution = None
            _request.reset(token)

    async def read(self, arguments):
        execution = self.execution
        if (
            execution is None
            or _active.get() is not execution
            or _request.get() is not self
        ):
            raise RuntimeError("Read outside its request")
        binding = self.binding
        execution.check(self.parent)
        execution.check(binding.name)
        child = self.runtime.tools[binding.name]
        if is_composed(child) or not _read_only(child):
            execution.reject("invalid_read_dependency")
        entry = next(
            (
                row
                for row in self.manager.dispatch_snapshot().entries.values()
                if row["name"] == binding.name
            ),
            None,
        )
        if (
            not entry
            or entry["provider_id"] != binding.provider_id
            or entry["tool_contract_revision"] != binding.revision
        ):
            execution.reject("source_contract_changed")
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
