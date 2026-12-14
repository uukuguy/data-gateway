"""Lightweight pure-Python mock server for JDK-free isolated verification."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
from pathlib import Path
import threading
from typing import Any

from .descriptor import HARD_MAX_REQUEST_BYTES, OperationDescriptor
from .errors import BusAccessError
from .typed_value import TypedValue, loads_strict_json, unwrap_envelope_numbers


class PythonMockServer:
    def __init__(
        self,
        *,
        bind: str,
        port: int,
        descriptor: OperationDescriptor,
        fixtures_dir: Path,
        service_token: str,
        admin_token: str,
    ) -> None:
        self.descriptor = descriptor
        self.service_token = service_token
        self.admin_token = admin_token
        self.cases_by_dev: dict[str, dict[str, Any]] = {}
        self._load_fixtures(fixtures_dir)
        self._lock = threading.Lock()
        self.source_call_count = 0
        self.wire_requests: list[dict[str, Any]] = []

        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _send(self, status: int, obj: dict[str, Any]) -> None:
                raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _auth(self, expected: str) -> bool:
                return hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + expected)

            def do_GET(self) -> None:
                if self.path == "/v1/health":
                    self._send(200, {
                        "status": "ready",
                        "mode": "python-mock",
                        "operation_id": owner.descriptor.operation_id,
                        "operation_revision": owner.descriptor.revision,
                        "descriptor_sha256": owner.descriptor.descriptor_sha256,
                    })
                    return
                if self.path == "/v1/capabilities":
                    if not self._auth(owner.service_token):
                        self._send(401, _err(None, "rejected", "unauthorized", "Invalid service token"))
                        return
                    self._send(200, {
                        "execution_mode": "remote",
                        "operation_id": owner.descriptor.operation_id,
                        "revision": owner.descriptor.revision,
                        "descriptor_sha256": owner.descriptor.descriptor_sha256,
                        "descriptor": owner.descriptor.raw,
                    })
                    return
                if self.path == "/v1/mock/stats":
                    if not self._auth(owner.admin_token):
                        self._send(401, _err(None, "rejected", "unauthorized", "Invalid admin token"))
                        return
                    with owner._lock:
                        self._send(200, {
                            "source_call_count": owner.source_call_count,
                            "wire_requests": list(owner.wire_requests),
                        })
                    return
                self._send(404, _err(None, "rejected", "not_found", "Unknown path"))

            def do_POST(self) -> None:
                if self.path != "/v1/invoke":
                    self._send(404, _err(None, "rejected", "not_found", "Unknown path"))
                    return
                if not self._auth(owner.service_token):
                    self._send(401, _err(None, "rejected", "unauthorized", "Invalid service token"))
                    return
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > HARD_MAX_REQUEST_BYTES:
                    self._send(413, _err(None, "invalid_argument", "request_limit_exceeded", "Request limit exceeded"))
                    return
                req = unwrap_envelope_numbers(loads_strict_json(self.rfile.read(length).decode("utf-8")))
                call_id = req.get("call_id")
                try:
                    clean = owner.descriptor.validate_params(req.get("params"))
                    wire = owner.descriptor.build_wire_request(clean)
                    with owner._lock:
                        owner.source_call_count += 1
                        seq = owner.source_call_count
                        owner.wire_requests.append(dict(wire, call_seq=seq))
                    case = owner.cases_by_dev.get(clean["sg_dev_id"])
                    if not case:
                        raise BusAccessError("source_exception", "mock_case_not_found", "Unknown mock dev_id", http_status=502)
                    mock_resp = case["mock_source_response"]
                    if not mock_resp.get("sdk_success"):
                        sc = mock_resp.get("source_code")
                        mapped = owner.descriptor.map_source_error(sc)
                        raise BusAccessError(mapped["category"], mapped["code"], mock_resp.get("source_message"), source_code=sc, http_status=502)
                    payload = TypedValue.from_wire(mock_resp["payload"])
                    comp, reason = owner.descriptor.evaluate_completeness(mock_resp.get("completeness_signals"))
                    self._send(200, {
                        "ok": True,
                        "call_id": call_id,
                        "operation_id": owner.descriptor.operation_id,
                        "operation_revision": owner.descriptor.revision,
                        "execution_mode": "remote",
                        "source_status": case["expected_response"]["source_status"],
                        "completeness": comp,
                        "completeness_reason": reason,
                        "evidence_ref": f"pymock://{case['case_id']}#{seq}",
                        "usage": {"source_calls": 1, "queue_ms": 0, "source_ms": 0, "total_ms": 0},
                        "payload": payload.to_wire(),
                    })
                except BusAccessError as exc:
                    self._send(exc.http_status or 400, _err(call_id, exc.category, exc.code, str(exc), source_code=exc.source_code))

        self._httpd = ThreadingHTTPServer((bind, port), Handler)

    def _load_fixtures(self, fixtures_dir: Path) -> None:
        for name in ("success-measure.json", "source-exception.json"):
            p = fixtures_dir / name
            if p.exists():
                doc = json.loads(p.read_text(encoding="utf-8"))
                self.cases_by_dev[doc["params"]["sg_dev_id"]] = doc
        edge = fixtures_dir / "edge-cases.json"
        if edge.exists():
            for doc in (json.loads(edge.read_text(encoding="utf-8")).get("cases") or {}).values():
                self.cases_by_dev[doc["params"]["sg_dev_id"]] = doc

    @property
    def port(self) -> int:
        return self._httpd.server_address[1]

    def serve_forever(self) -> None:
        self._httpd.serve_forever()

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


def _err(call_id: str | None, category: str, code: str, message: str, *, source_code: str | None = None) -> dict[str, Any]:
    return {
        "ok": False,
        "call_id": call_id,
        "error": {
            "category": category,
            "code": code,
            "source_code": source_code,
            "retryable": False,
            "message": message,
        },
    }
