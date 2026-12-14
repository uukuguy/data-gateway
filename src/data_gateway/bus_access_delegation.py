"""Gateway delegation issuer, atomic revocation store, and P10 compatibility matrix verifier."""

from __future__ import annotations

import base64
from dataclasses import asdict, dataclass
import hashlib
import hmac
import json
from pathlib import Path
from typing import Any

from .atomic_files import atomic_write_json, file_lock


@dataclass(frozen=True)
class DelegationScope:
    delegation_id: str
    parent_execution_id: str
    user_id: str
    tool_id: str
    tool_revision: str
    program_sha256: str
    operation_id: str
    operation_revision: str
    descriptor_sha256: str
    allowed_objects: tuple[str, ...]
    allowed_metrics: tuple[str, ...]
    allowed_data_sources: tuple[str, ...]
    window_start_ms: int
    window_end_ms: int
    deadline_epoch_ms: int
    max_calls: int
    max_response_bytes: int = 2_162_688


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def issue_delegation_token(secret: str | bytes, scope: DelegationScope) -> str:
    """Sign a canonical JSON delegation payload with HMAC-SHA256 for Java DelegationVerifier."""
    secret_bytes = secret.encode("utf-8") if isinstance(secret, str) else secret
    if len(secret_bytes) < 16:
        raise ValueError("Delegation secret must be at least 16 bytes")
    claims = {
        "delegation_id": scope.delegation_id,
        "parent_execution_id": scope.parent_execution_id,
        "user_id": scope.user_id,
        "tool_id": scope.tool_id,
        "tool_revision": scope.tool_revision,
        "program_sha256": scope.program_sha256,
        "operation_id": scope.operation_id,
        "operation_revision": scope.operation_revision,
        "descriptor_sha256": scope.descriptor_sha256,
        "allowed_objects": list(scope.allowed_objects),
        "allowed_metrics": list(scope.allowed_metrics),
        "allowed_data_sources": list(scope.allowed_data_sources),
        "window_start_ms": int(scope.window_start_ms),
        "window_end_ms": int(scope.window_end_ms),
        "deadline_epoch_ms": int(scope.deadline_epoch_ms),
        "max_calls": int(scope.max_calls),
        "max_response_bytes": int(scope.max_response_bytes),
    }
    payload_bytes = json.dumps(
        claims, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    sig_bytes = hmac.new(secret_bytes, payload_bytes, hashlib.sha256).digest()
    return f"{_b64url_encode(payload_bytes)}.{_b64url_encode(sig_bytes)}"


class RevocationStore:
    """Atomic 0600 file-backed revocation list shared with BusAccessServer."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock_path = self.path.with_name(f".{self.path.name}.lock")

    def revoked_ids(self) -> list[str]:
        if not self.path.exists():
            return []
        data = json.loads(self.path.read_text(encoding="utf-8"))
        return [str(x) for x in data.get("revoked_ids", [])]

    def revoke(self, target_id: str) -> list[str]:
        if not target_id:
            raise ValueError("target_id required")
        with file_lock(self._lock_path):
            current = set(self.revoked_ids())
            current.add(target_id)
            ordered = sorted(current)
            atomic_write_json(self.path, {"revoked_ids": ordered}, mode=0o600, sync_parent=True)
            return ordered


@dataclass(frozen=True)
class CompatibilityCheckResult:
    ok: bool
    status: str
    bundle_id: str | None
    frozen_tools: tuple[str, ...]
    reason: str | None = None


def load_compatibility_matrix(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def verify_bundle_compatibility(
    matrix: dict[str, Any],
    candidate: dict[str, Any],
) -> CompatibilityCheckResult:
    """Verify a candidate bundle combination; reject and freeze affected tools without silent downgrade."""
    affected_tools = tuple(candidate.get("affected_tools", ()))
    for bundle in matrix.get("bundles", []):
        if bundle.get("status") != "approved":
            continue
        if (
            bundle.get("operation_id") == candidate.get("operation_id")
            and bundle.get("operation_revision") == candidate.get("operation_revision")
            and bundle.get("descriptor_sha256") == candidate.get("descriptor_sha256")
            and bundle.get("client_python_version") == candidate.get("client_python_version")
            and bundle.get("client_java_version") == candidate.get("client_java_version")
            and bundle.get("service_java_version") == candidate.get("service_java_version")
            and candidate.get("sdk_version") in bundle.get("sdk_versions", [])
        ):
            return CompatibilityCheckResult(
                ok=True,
                status="approved",
                bundle_id=bundle["bundle_id"],
                frozen_tools=(),
            )
    return CompatibilityCheckResult(
        ok=False,
        status="frozen_incompatible",
        bundle_id=None,
        frozen_tools=affected_tools,
        reason="No approved compatible bundle matches candidate operation/descriptor/SDK/client versions; silent downgrade forbidden",
    )


def select_rollback_bundle(
    matrix: dict[str, Any],
    *,
    operation_id: str,
    target_bundle_id: str | None = None,
) -> dict[str, Any]:
    """Select an explicitly approved prior bundle for rollback without silent downgrade."""
    approved = [
        b for b in matrix.get("bundles", [])
        if b.get("status") == "approved" and b.get("operation_id") == operation_id
    ]
    if target_bundle_id is not None:
        for bundle in approved:
            if bundle.get("bundle_id") == target_bundle_id:
                return dict(bundle)
        raise ValueError(f"Approved rollback bundle not found: {target_bundle_id}")
    if not approved:
        raise ValueError(f"No approved rollback bundle available for {operation_id}")
    return dict(approved[-1])
