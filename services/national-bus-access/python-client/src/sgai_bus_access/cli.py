"""CLI entry points for standalone Python verification and mock server."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time
from typing import Any

from .client import BusAccessClient
from .descriptor import HARD_MAX_RESPONSE_BYTES, OperationDescriptor, sha256_canonical_hex
from .errors import BusAccessError
from .mock_server import PythonMockServer
from .typed_value import TypedValue, loads_strict_json, unwrap_envelope_numbers


def verify_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify Python BusAccessClient against P10 fixtures")
    parser.add_argument("--mode", choices=("remote", "replay"), required=True)
    parser.add_argument("--descriptor", required=True)
    parser.add_argument("--fixture", required=True)
    parser.add_argument("--case")
    parser.add_argument("--url")
    parser.add_argument("--token")
    parser.add_argument("--delegation", default="")
    parser.add_argument("--replay-store")
    parser.add_argument("--call-id", default=f"py-verify-{int(time.time() * 1000)}")
    parser.add_argument("--parent-execution-id", default="py-parent-1")
    parser.add_argument("--deadline-ms", type=int, default=5000)
    parser.add_argument("--max-response-bytes", type=int, default=HARD_MAX_RESPONSE_BYTES)
    parser.add_argument("--expect-error", action="store_true")
    parser.add_argument("--output")
    args = parser.parse_args(argv)

    descriptor = OperationDescriptor.from_file(args.descriptor)
    raw_fixture = loads_strict_json(Path(args.fixture).read_text(encoding="utf-8"))
    if args.case:
        raw_case = raw_fixture["cases"][args.case]
    else:
        raw_case = raw_fixture
    case_meta = unwrap_envelope_numbers(raw_case)

    if args.mode == "remote":
        if not args.url or not args.token:
            parser.error("--url and --token are required for --mode remote")
        client = BusAccessClient.remote(
            args.url,
            args.token,
            descriptor,
            max_response_bytes=args.max_response_bytes,
        )
    else:
        if not args.replay_store:
            parser.error("--replay-store is required for --mode replay")
        client = BusAccessClient.replay(args.replay_store, descriptor)

    diffs: list[str] = []
    report: dict[str, Any] = {
        "mode": args.mode,
        "case_id": case_meta.get("case_id"),
        "operation_id": descriptor.operation_id,
        "operation_revision": descriptor.revision,
    }
    try:
        resp = client.invoke(
            call_id=args.call_id,
            parent_execution_id=args.parent_execution_id,
            delegation_token=args.delegation,
            remaining_deadline_ms=args.deadline_ms,
            params=case_meta["params"],
        )
        wire_payload = resp.payload.to_wire()
        report.update(
            {
                "outcome": "response",
                "execution_mode": resp.execution_mode,
                "source_status": resp.source_status,
                "completeness": resp.completeness,
                "completeness_reason": resp.completeness_reason,
                "evidence_ref": resp.evidence_ref,
                "usage": resp.usage,
                "raw_wire_bytes": resp.raw_wire_bytes,
                "payload_canonical_sha256": sha256_canonical_hex(wire_payload),
                "payload": wire_payload,
            }
        )
        expected = case_meta.get("expected_response")
        if expected is None:
            diffs.append("Expected error, but received response")
        else:
            for field in ("operation_id", "operation_revision", "source_status", "completeness", "completeness_reason"):
                if getattr(resp, field) != expected.get(field):
                    diffs.append(f"{field} mismatch: expected={expected.get(field)!r} actual={getattr(resp, field)!r}")
            expected_payload = TypedValue.from_wire(raw_case["expected_response"]["payload"])
            if expected_payload != resp.payload:
                diffs.append("payload mismatch")
            resp.payload.as_host()
    except BusAccessError as err:
        report.update(
            {
                "outcome": "error",
                "error": {
                    "category": err.category,
                    "code": err.code,
                    "source_code": err.source_code,
                    "retryable": err.retryable,
                    "message": str(err),
                },
            }
        )
        expected_err = case_meta.get("expected_error")
        if expected_err is None:
            if not args.expect_error:
                diffs.append(f"Expected response, got error: {err.category}/{err.code}: {err}")
        else:
            if err.category != expected_err.get("category"):
                diffs.append(f"error.category mismatch: expected={expected_err.get('category')!r} actual={err.category!r}")
            if err.code != expected_err.get("code"):
                diffs.append(f"error.code mismatch: expected={expected_err.get('code')!r} actual={err.code!r}")
            if "source_code" in expected_err and err.source_code != expected_err.get("source_code"):
                diffs.append(f"error.source_code mismatch: expected={expected_err.get('source_code')!r} actual={err.source_code!r}")
            if "retryable" in expected_err and err.retryable != expected_err.get("retryable"):
                diffs.append(f"error.retryable mismatch: expected={expected_err.get('retryable')!r} actual={err.retryable!r}")

    report["diffs"] = diffs
    report["passed"] = not diffs
    out_text = json.dumps(report, ensure_ascii=False, separators=(",", ":"))
    if args.output:
        Path(args.output).write_text(out_text, encoding="utf-8")
    print(out_text)
    return 0 if not diffs else 1


def mock_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run standalone Python mock BusAccessServer")
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--port-file")
    parser.add_argument("--descriptor", required=True)
    parser.add_argument("--fixtures", required=True)
    parser.add_argument("--service-token", required=True)
    parser.add_argument("--admin-token", required=True)
    args = parser.parse_args(argv)

    descriptor = OperationDescriptor.from_file(args.descriptor)
    server = PythonMockServer(
        bind=args.bind,
        port=args.port,
        descriptor=descriptor,
        fixtures_dir=Path(args.fixtures),
        service_token=args.service_token,
        admin_token=args.admin_token,
    )
    if args.port_file:
        Path(args.port_file).write_text(str(server.port), encoding="utf-8")
    print(f"PYTHON_MOCK_SERVER_READY {args.bind}:{server.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()
    return 0


if __name__ == "__main__":
    sys.exit(verify_main())
