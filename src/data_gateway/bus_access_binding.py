"""Request-scoped delegation binding and offline admission checks for P10 bus-access tools."""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
import hashlib
import json
import os
from pathlib import Path
import re
import time
from typing import Any
import uuid

from .bus_access_delegation import (
    DelegationScope,
    issue_delegation_token,
    load_compatibility_matrix,
    verify_bundle_compatibility,
)
from .execution_budget import remaining_timeout
from .platform_execution import _active, dispatch
from .provider_access import current_principal
from .toolset_runtime import response_value

_HEX64_RE = re.compile(r"^[0-9a-f]{64}\Z")
_bus_request: ContextVar[_BusAccessRequest | None] = ContextVar("bus_access_request", default=None)


def _canonical_sha256(obj: dict[str, Any]) -> str:
    text = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class BusAccessBinding:
    operation_id: str
    operation_revision: str
    descriptor_sha256: str
    program_sha256: str
    tool_revision: str
    allowed_objects: tuple[str, ...]
    allowed_metrics: tuple[str, ...]
    allowed_data_sources: tuple[str, ...]
    max_calls: int = 1
    max_response_bytes: int = 2_162_688
    service_key: str = "national-bus-access"
    sdk_version: str = "synthetic_only"

    def __post_init__(self) -> None:
        for field_name in ("operation_id", "operation_revision", "tool_revision", "service_key", "sdk_version"):
            val = getattr(self, field_name)
            if not isinstance(val, str) or not val.strip():
                raise ValueError(f"BusAccessBinding requires non-empty {field_name}")
        for digest_name in ("descriptor_sha256", "program_sha256"):
            val = getattr(self, digest_name)
            if not isinstance(val, str) or not _HEX64_RE.fullmatch(val):
                raise ValueError(f"BusAccessBinding requires 64-hex {digest_name}")
        for scope_name in ("allowed_objects", "allowed_metrics", "allowed_data_sources"):
            items = getattr(self, scope_name)
            if not items or any(not isinstance(x, str) or not x for x in items):
                raise ValueError(f"BusAccessBinding requires non-empty {scope_name}")
        if self.max_calls < 1:
            raise ValueError("BusAccessBinding.max_calls must be >= 1")
        if not 1 <= self.max_response_bytes <= 2_162_688:
            raise ValueError("BusAccessBinding.max_response_bytes must be within 1..2162688")


@dataclass(frozen=True)
class DelegatedBusGrant:
    delegation_id: str
    parent_execution_id: str
    delegation_token: str
    service_url: str
    service_token: str
    descriptor_path: str
    operation_id: str
    operation_revision: str
    descriptor_sha256: str
    remaining_deadline_ms: int
    max_calls: int
    max_response_bytes: int


def bus_access_bound(binding: BusAccessBinding):
    """Inject a request-scoped BusDelegationContext as the first positional argument."""
    if not isinstance(binding, BusAccessBinding):
        raise TypeError("Expected BusAccessBinding")

    def decorate(function):
        @wraps(function)
        async def handler(**arguments):
            request = _bus_request.get()
            if request is None or request.handler is not handler or request.used:
                raise RuntimeError("Missing bus access delegation context")
            request.used = True
            packet = await function(request.context, **arguments)
            return request.with_evidence(packet)

        handler.bus_access_v1 = binding
        return handler

    return decorate


def bus_access_binding(tool) -> BusAccessBinding | None:
    handler = getattr(tool, "handler", None)
    binding = getattr(handler, "bus_access_v1", None)
    return binding if isinstance(binding, BusAccessBinding) else None


def is_bus_access_bound(tool) -> bool:
    return bus_access_binding(tool) is not None


def bus_access_binding_contract(tool) -> dict[str, Any]:
    binding = bus_access_binding(tool)
    if binding is None:
        return {}
    return {
        "bus_access_v1": {
            "operation_id": binding.operation_id,
            "operation_revision": binding.operation_revision,
            "descriptor_sha256": binding.descriptor_sha256,
            "program_sha256": binding.program_sha256,
            "tool_revision": binding.tool_revision,
            "allowed_objects": list(binding.allowed_objects),
            "allowed_metrics": list(binding.allowed_metrics),
            "allowed_data_sources": list(binding.allowed_data_sources),
            "max_calls": binding.max_calls,
            "max_response_bytes": binding.max_response_bytes,
            "service_key": binding.service_key,
            "sdk_version": binding.sdk_version,
        }
    }


def _resolve_secret(conn: dict[str, Any], value_key: str, env_key: str) -> str | None:
    direct = conn.get(value_key)
    if isinstance(direct, str) and direct:
        return direct
    env_name = conn.get(env_key)
    if isinstance(env_name, str) and env_name:
        env_val = os.environ.get(env_name)
        if env_val:
            return env_val
    return None


def bus_access_admission_failure(binding: BusAccessBinding, runtime) -> str | None:
    """Validate bus-access descriptor & compatibility strictly from local files (zero network I/O)."""
    connections = getattr(runtime, "tool_connections", None) or {}
    conn = connections.get(binding.service_key)
    if not isinstance(conn, dict):
        return "bus_access_not_configured"
    url = conn.get("url")
    descriptor_path = conn.get("descriptor_path")
    service_token = _resolve_secret(conn, "service_token", "service_token_env")
    delegation_secret = _resolve_secret(conn, "delegation_secret", "delegation_secret_env")
    if not (isinstance(url, str) and url and isinstance(descriptor_path, str) and descriptor_path and service_token and delegation_secret):
        return "bus_access_not_configured"
    if len(delegation_secret.encode("utf-8")) < 16:
        return "bus_access_not_configured"

    desc_file = Path(descriptor_path)
    if not desc_file.is_file():
        return "bus_access_descriptor_invalid"
    try:
        desc = json.loads(desc_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "bus_access_descriptor_invalid"

    declared_sha = desc.get("descriptor_sha256")
    if not isinstance(declared_sha, str) or not _HEX64_RE.fullmatch(declared_sha):
        return "bus_access_descriptor_invalid"
    without_digest = dict(desc)
    without_digest.pop("descriptor_sha256", None)
    if _canonical_sha256(without_digest) != declared_sha:
        return "bus_access_descriptor_invalid"

    if desc.get("operation_id") != binding.operation_id or desc.get("revision") != binding.operation_revision:
        return "bus_access_operation_mismatch"
    if declared_sha != binding.descriptor_sha256:
        return "bus_access_descriptor_mismatch"

    limits = desc.get("limits") or {}
    max_resp = limits.get("max_response_bytes")
    if not isinstance(max_resp, int) or binding.max_response_bytes > max_resp:
        return "bus_access_limit_exceeded"

    matrix_path = conn.get("compatibility_matrix_path")
    if isinstance(matrix_path, str) and matrix_path:
        matrix_file = Path(matrix_path)
        if not matrix_file.is_file():
            return "bus_access_incompatible_bundle"
        try:
            matrix = load_compatibility_matrix(matrix_file)
        except (OSError, ValueError):
            return "bus_access_incompatible_bundle"
        check = verify_bundle_compatibility(
            matrix,
            {
                "operation_id": binding.operation_id,
                "operation_revision": binding.operation_revision,
                "descriptor_sha256": binding.descriptor_sha256,
                "client_python_version": conn.get("client_python_version", "0.2.0"),
                "client_java_version": conn.get("client_java_version", "0.2.0"),
                "service_java_version": conn.get("service_java_version", "0.2.0"),
                "sdk_version": conn.get("sdk_version", binding.sdk_version),
                "affected_tools": [binding.operation_id],
            },
        )
        if not check.ok:
            return "bus_access_incompatible_bundle"
    return None


def _read_only(tool) -> bool:
    effects = getattr(tool, "annotations", None)
    return (
        effects is not None
        and effects.readOnlyHint is True
        and effects.destructiveHint is False
        and effects.openWorldHint is False
    )


def valid_bus_access_tool(tool) -> bool:
    defn = getattr(tool, "definition", None)
    exec_binding = getattr(defn, "execution", None)
    return bool(exec_binding is not None and exec_binding.kind == "local" and _read_only(tool))


class BusDelegationContext:
    """Request-scoped helper provided to @bus_access_bound handlers to mint short-lived delegations."""

    def __init__(self, request: _BusAccessRequest) -> None:
        self._request = request

    @property
    def parent_execution_id(self) -> str:
        return self._request.parent_execution_id

    @property
    def binding(self) -> BusAccessBinding:
        return self._request.binding

    def issue_delegation(
        self,
        *,
        window_start_ms: int,
        window_end_ms: int,
        allowed_objects: tuple[str, ...] | list[str] | None = None,
        allowed_metrics: tuple[str, ...] | list[str] | None = None,
        allowed_data_sources: tuple[str, ...] | list[str] | None = None,
        user_id: str | None = None,
    ) -> DelegatedBusGrant:
        self._request.check_scope()
        execution = self._request.execution
        execution.check(self._request.parent)
        binding = self._request.binding

        if not isinstance(window_start_ms, int) or not isinstance(window_end_ms, int) or window_start_ms >= window_end_ms:
            execution.reject("bus_access_invalid_window")

        objs = tuple(allowed_objects) if allowed_objects is not None else binding.allowed_objects
        mets = tuple(allowed_metrics) if allowed_metrics is not None else binding.allowed_metrics
        srcs = tuple(allowed_data_sources) if allowed_data_sources is not None else binding.allowed_data_sources
        if (
            not objs
            or not mets
            or not srcs
            or not set(objs) <= set(binding.allowed_objects)
            or not set(mets) <= set(binding.allowed_metrics)
            or not set(srcs) <= set(binding.allowed_data_sources)
        ):
            execution.reject("bus_access_scope_exceeded")

        if len(self._request.delegations) >= binding.max_calls:
            execution.reject("bus_access_budget_exhausted")

        conn = (getattr(self._request.runtime, "tool_connections", None) or {}).get(binding.service_key) or {}
        service_token = _resolve_secret(conn, "service_token", "service_token_env")
        delegation_secret = _resolve_secret(conn, "delegation_secret", "delegation_secret_env")
        url = conn.get("url")
        descriptor_path = conn.get("descriptor_path")
        if not (url and descriptor_path and service_token and delegation_secret):
            execution.reject("bus_access_not_configured")

        remaining_s = remaining_timeout(self._request.runtime.max_seconds)
        remaining_ms = max(1, int(remaining_s * 1000))
        deadline_epoch_ms = int(time.time() * 1000) + remaining_ms
        principal = user_id or current_principal.get() or "gateway-principal"
        delegation_id = f"del-{uuid.uuid4().hex[:16]}"
        scope = DelegationScope(
            delegation_id=delegation_id,
            parent_execution_id=self._request.parent_execution_id,
            user_id=str(principal),
            tool_id=self._request.parent,
            tool_revision=binding.tool_revision,
            program_sha256=binding.program_sha256,
            operation_id=binding.operation_id,
            operation_revision=binding.operation_revision,
            descriptor_sha256=binding.descriptor_sha256,
            allowed_objects=objs,
            allowed_metrics=mets,
            allowed_data_sources=srcs,
            window_start_ms=window_start_ms,
            window_end_ms=window_end_ms,
            deadline_epoch_ms=deadline_epoch_ms,
            max_calls=binding.max_calls,
            max_response_bytes=binding.max_response_bytes,
        )
        token = issue_delegation_token(delegation_secret, scope)
        self._request.delegations.append(
            {
                "delegation_id": delegation_id,
                "allowed_objects": list(objs),
                "allowed_metrics": list(mets),
                "allowed_data_sources": list(srcs),
                "window_start_ms": window_start_ms,
                "window_end_ms": window_end_ms,
            }
        )
        return DelegatedBusGrant(
            delegation_id=delegation_id,
            parent_execution_id=self._request.parent_execution_id,
            delegation_token=token,
            service_url=str(url),
            service_token=service_token,
            descriptor_path=str(descriptor_path),
            operation_id=binding.operation_id,
            operation_revision=binding.operation_revision,
            descriptor_sha256=binding.descriptor_sha256,
            remaining_deadline_ms=remaining_ms,
            max_calls=binding.max_calls,
            max_response_bytes=binding.max_response_bytes,
        )


class _BusAccessRequest:
    def __init__(self, manager, runtime, parent: str) -> None:
        self.manager = manager
        self.runtime = runtime
        self.parent = parent
        tool = runtime.tools[parent]
        self.handler = tool.handler
        binding = bus_access_binding(tool)
        if binding is None:
            raise RuntimeError("Missing bus_access_v1 binding")
        self.binding = binding
        self.parent_execution_id = f"gw-exec-{uuid.uuid4().hex[:16]}"
        self.delegations: list[dict[str, Any]] = []
        self.used = False
        self.execution = None
        self.context = BusDelegationContext(self)

    def check_scope(self) -> None:
        if (
            self.execution is None
            or _active.get() is not self.execution
            or _bus_request.get() is not self
        ):
            raise RuntimeError("Bus access delegation outside its request")

    async def call_tool(self, name: str, arguments: dict[str, Any]):
        self.execution = execution = _active.get()
        token = _bus_request.set(self)
        try:
            execution.check(name)
            tool = self.runtime.tools[name]
            if not valid_bus_access_tool(tool):
                execution.reject("invalid_composition")
            failure = bus_access_admission_failure(self.binding, self.runtime)
            if failure:
                execution.reject(failure)
            response = await self.runtime.call(name, arguments)
            execution.check(name)
            return response
        finally:
            self.execution = None
            _bus_request.reset(token)

    def with_evidence(self, packet: Any) -> Any:
        self.execution.check(self.parent)
        if not isinstance(packet, dict):
            return packet
        provenance = dict(packet.get("provenance") or {})
        provenance["bus_access_delegation"] = {
            "parent_execution_id": self.parent_execution_id,
            "operation_id": self.binding.operation_id,
            "operation_revision": self.binding.operation_revision,
            "descriptor_sha256": self.binding.descriptor_sha256,
            "program_sha256": self.binding.program_sha256,
            "tool_revision": self.binding.tool_revision,
            "delegations": list(self.delegations),
        }
        return {**packet, "provenance": provenance}


async def dispatch_bus_access(manager, runtime, name: str, arguments: dict[str, Any], *, limits=None):
    request = _BusAccessRequest(manager, runtime, name)
    return await dispatch(
        request, runtime, lambda: manager.runtime, name, arguments, {}, limits=limits
    )
