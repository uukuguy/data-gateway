"""Pure-stdlib remote and offline-replay client for SGAI National Bus Access Service."""

from __future__ import annotations

from dataclasses import dataclass
import http.client
import json
from pathlib import Path
import socket
from typing import Any
from urllib.parse import urlparse

from .descriptor import HARD_MAX_RESPONSE_BYTES, OperationDescriptor
from .errors import BusAccessError
from .typed_value import TypedValue, loads_strict_json, unwrap_envelope_numbers


@dataclass(frozen=True)
class BusAccessResponse:
    call_id: str
    operation_id: str
    operation_revision: str
    execution_mode: str
    source_status: str
    completeness: str
    completeness_reason: str
    payload: TypedValue
    evidence_ref: str
    usage: dict[str, Any]
    raw_wire_bytes: int


class BusAccessClient:
    def __init__(
        self,
        *,
        base_url: str | None,
        service_token: str | None,
        descriptor: OperationDescriptor,
        max_response_bytes: int,
        replay_store_path: Path | None,
    ) -> None:
        self._base_url = base_url
        self._service_token = service_token
        self.descriptor = descriptor
        self.max_response_bytes = min(HARD_MAX_RESPONSE_BYTES, max_response_bytes, descriptor.max_response_bytes)
        self._replay_store_path = replay_store_path

    @classmethod
    def remote(
        cls,
        base_url: str,
        service_token: str,
        descriptor: OperationDescriptor,
        *,
        max_response_bytes: int = HARD_MAX_RESPONSE_BYTES,
    ) -> BusAccessClient:
        if not base_url:
            raise ValueError("base_url required")
        if not service_token:
            raise ValueError("service_token required")
        return cls(
            base_url=base_url.rstrip("/"),
            service_token=service_token,
            descriptor=descriptor,
            max_response_bytes=max_response_bytes,
            replay_store_path=None,
        )

    @classmethod
    def replay(cls, replay_store_path: str | Path, descriptor: OperationDescriptor) -> BusAccessClient:
        return cls(
            base_url=None,
            service_token=None,
            descriptor=descriptor,
            max_response_bytes=HARD_MAX_RESPONSE_BYTES,
            replay_store_path=Path(replay_store_path),
        )

    def fetch_capabilities(self, *, timeout_seconds: float = 5.0) -> dict[str, Any]:
        if self._replay_store_path is not None:
            return {
                "execution_mode": "replay",
                "operation_id": self.descriptor.operation_id,
                "revision": self.descriptor.revision,
                "descriptor_sha256": self.descriptor.descriptor_sha256,
            }
        status, raw = self._http_request("GET", "/v1/capabilities", None, timeout_seconds)
        data = unwrap_envelope_numbers(loads_strict_json(raw.decode("utf-8")))
        if status != 200:
            raise BusAccessError("rejected", "capabilities_failed", f"Capabilities HTTP {status}", http_status=status)
        return data

    def invoke(
        self,
        *,
        call_id: str,
        parent_execution_id: str,
        delegation_token: str,
        remaining_deadline_ms: int,
        params: dict[str, Any],
    ) -> BusAccessResponse:
        if not call_id:
            raise BusAccessError("invalid_argument", "missing_call_id", "call_id is required")
        clean_params = self.descriptor.validate_params(params)
        if remaining_deadline_ms <= 0:
            raise BusAccessError("timeout", "deadline_exceeded", "remaining_deadline_ms must be positive", call_id=call_id)
        if self._replay_store_path is not None:
            return self._invoke_replay(call_id, clean_params)
        return self._invoke_remote(call_id, parent_execution_id, delegation_token, remaining_deadline_ms, clean_params)

    def _invoke_replay(self, call_id: str, clean_params: dict[str, Any]) -> BusAccessResponse:
        try:
            store = unwrap_envelope_numbers(loads_strict_json(self._replay_store_path.read_text(encoding="utf-8")))
        except OSError as exc:
            raise BusAccessError("replay_miss", "replay_store_unreadable", str(exc), call_id=call_id) from exc
        if store.get("descriptor_sha256") != self.descriptor.descriptor_sha256:
            raise BusAccessError(
                "version_incompatible",
                "replay_descriptor_mismatch",
                "Replay store descriptor_sha256 mismatch",
                call_id=call_id,
            )
        entries = store.get("entries") or {}
        key = self.descriptor.replay_key(clean_params)
        if key not in entries:
            raise BusAccessError("replay_miss", "replay_miss", f"No replay entry for digest {key}", call_id=call_id)
        entry = entries[key]
        if entry.get("kind") == "error":
            err = entry["error"]
            raise _to_error(err, 0, call_id)
        resp = entry["response"]
        # Re-parse raw replay store entry without unwrapping payload numbers so TypedValue enforces strict wire tags.
        raw_store = loads_strict_json(self._replay_store_path.read_text(encoding="utf-8"))
        raw_payload = raw_store["entries"][key]["response"]["payload"]
        payload = TypedValue.from_wire(raw_payload)
        return BusAccessResponse(
            call_id=call_id,
            operation_id=resp["operation_id"],
            operation_revision=resp["operation_revision"],
            execution_mode="replay",
            source_status=resp["source_status"],
            completeness=resp["completeness"],
            completeness_reason=resp["completeness_reason"],
            payload=payload,
            evidence_ref=resp["evidence_ref"],
            usage=dict(resp["usage"]),
            raw_wire_bytes=0,
        )

    def _invoke_remote(
        self,
        call_id: str,
        parent_execution_id: str,
        delegation_token: str,
        remaining_deadline_ms: int,
        clean_params: dict[str, Any],
    ) -> BusAccessResponse:
        req_body = json.dumps(
            {
                "call_id": call_id,
                "parent_execution_id": parent_execution_id,
                "delegation_token": delegation_token,
                "operation_id": self.descriptor.operation_id,
                "operation_revision": self.descriptor.revision,
                "descriptor_sha256": self.descriptor.descriptor_sha256,
                "remaining_deadline_ms": remaining_deadline_ms,
                "params": clean_params,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(req_body) > self.descriptor.max_request_bytes:
            raise BusAccessError("invalid_argument", "request_limit_exceeded", "Request exceeds max_request_bytes", call_id=call_id)

        timeout_s = max(0.1, remaining_deadline_ms / 1000.0)
        status, raw = self._http_request("POST", "/v1/invoke", req_body, timeout_s, call_id=call_id)
        envelope = loads_strict_json(raw.decode("utf-8"))
        if envelope.get("ok") is True:
            payload = TypedValue.from_wire(envelope["payload"])
            meta = unwrap_envelope_numbers(envelope)
            return BusAccessResponse(
                call_id=meta["call_id"],
                operation_id=meta["operation_id"],
                operation_revision=meta["operation_revision"],
                execution_mode=meta["execution_mode"],
                source_status=meta["source_status"],
                completeness=meta["completeness"],
                completeness_reason=meta["completeness_reason"],
                payload=payload,
                evidence_ref=meta["evidence_ref"],
                usage=dict(meta["usage"]),
                raw_wire_bytes=len(raw),
            )
        err = unwrap_envelope_numbers(envelope.get("error"))
        if not isinstance(err, dict):
            raise BusAccessError("execution_unknown", "missing_error_body", "Error response missing error body", http_status=status, call_id=call_id)
        raise _to_error(err, status, call_id)

    def _http_request(
        self,
        method: str,
        suffix: str,
        body: bytes | None,
        timeout_seconds: float,
        *,
        call_id: str | None = None,
    ) -> tuple[int, bytes]:
        parsed = urlparse(self._base_url)
        host = parsed.hostname
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        base_path = parsed.path.rstrip("/")
        conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
        conn = conn_cls(host, port, timeout=timeout_seconds)
        request_sent = False
        try:
            headers = {"Authorization": f"Bearer {self._service_token}"}
            if body is not None:
                headers["Content-Type"] = "application/json; charset=utf-8"
            conn.request(method, base_path + suffix, body=body, headers=headers)
            request_sent = True
            resp = conn.getresponse()
            buf = bytearray()
            while True:
                chunk = resp.read(8192)
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > self.max_response_bytes:
                    raise BusAccessError(
                        "source_response_limit",
                        "source_response_limit",
                        f"Response exceeds limit of {self.max_response_bytes} bytes",
                        http_status=resp.status,
                        call_id=call_id,
                    )
            return resp.status, bytes(buf)
        except BusAccessError:
            raise
        except (TimeoutError, socket.timeout) as exc:
            raise BusAccessError("timeout", "request_timeout", str(exc), call_id=call_id) from exc
        except (http.client.RemoteDisconnected, http.client.IncompleteRead, ConnectionResetError, BrokenPipeError, EOFError) as exc:
            if request_sent:
                raise BusAccessError("execution_unknown", "connection_lost_after_send", str(exc), call_id=call_id) from exc
            raise BusAccessError("rejected", "connection_failed", str(exc), call_id=call_id) from exc
        except OSError as exc:
            if request_sent:
                raise BusAccessError("execution_unknown", "transport_error_after_send", str(exc), call_id=call_id) from exc
            raise BusAccessError("rejected", "transport_error", str(exc), call_id=call_id) from exc
        finally:
            conn.close()


def _to_error(err: dict[str, Any], status: int, call_id: str) -> BusAccessError:
    return BusAccessError(
        str(err["category"]),
        str(err["code"]),
        err.get("message"),
        source_code=err.get("source_code"),
        http_status=status,
        call_id=call_id,
        retryable=bool(err.get("retryable", False)),
    )
