"""P10.2 isolated governance tests: edge cases, exact 2,162,688 byte bounds, revocation, shared budget, disconnect, audit, and compatibility."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVICE_DIR = ROOT / "services/national-bus-access"
DESCRIPTOR_PATH = SERVICE_DIR / "descriptors/acline-dev-measure-synthetic-v1.json"
FIXTURES_DIR = SERVICE_DIR / "fixtures/acline-dev-measure-synthetic-v1"
MATRIX_PATH = SERVICE_DIR / "compatibility-matrix.json"

sys.path.insert(0, str(SERVICE_DIR / "python-client/src"))
sys.path.insert(0, str(ROOT / "src"))

from data_gateway.bus_access_delegation import (
    DelegationScope,
    RevocationStore,
    issue_delegation_token,
    load_compatibility_matrix,
    select_rollback_bundle,
    verify_bundle_compatibility,
)
from sgai_bus_access import BusAccessClient, BusAccessError, OperationDescriptor


@pytest.fixture(scope="module")
def java_build(tmp_path_factory):
    out = tmp_path_factory.mktemp("p10-gov-jars")
    client_classes = out / "client-classes"
    service_classes = out / "service-classes"
    client_classes.mkdir()
    service_classes.mkdir()

    client_sources = sorted(str(p) for p in (SERVICE_DIR / "java/client/src/com/sgai/busaccess").glob("*.java"))
    service_sources = sorted(str(p) for p in (SERVICE_DIR / "java/service/src/com/sgai/busaccess/service").glob("*.java"))
    subprocess.run(["javac", "--release", "8", "-encoding", "UTF-8", "-d", str(client_classes), *client_sources], check=True)
    subprocess.run(
        ["javac", "--release", "8", "-encoding", "UTF-8", "-cp", str(client_classes), "-d", str(service_classes), *service_sources],
        check=True,
    )
    client_jar = out / "bus-access-client.jar"
    subprocess.run(["jar", "--create", "--file", str(client_jar), "-C", str(client_classes), "."], check=True)
    return {"client_jar": client_jar, "client_classes": client_classes, "service_classes": service_classes}


def _start_server(
    java_build,
    tmp_path: Path,
    *,
    max_concurrency: int = 4,
    policy: dict | None = None,
):
    service_token = "svc-p10-gov-token-secret"
    admin_token = "adm-p10-gov-token-secret"
    delegation_secret = "del-p10-gov-hmac-secret-987654"
    port_file = tmp_path / "server.port"
    audit_log = tmp_path / "audit.jsonl"
    revocation_file = tmp_path / "revocations.json"
    cmd = [
        "java",
        "-cp",
        f"{java_build['service_classes']}:{java_build['client_classes']}",
        "com.sgai.busaccess.service.BusAccessServer",
        "--bind", "127.0.0.1",
        "--port", "0",
        "--port-file", str(port_file),
        "--mode", "mock",
        "--descriptor", str(DESCRIPTOR_PATH),
        "--fixtures", str(FIXTURES_DIR),
        "--service-token", service_token,
        "--admin-token", admin_token,
        "--delegation-secret", delegation_secret,
        "--revocation-file", str(revocation_file),
        "--audit-log", str(audit_log),
        "--max-concurrency", str(max_concurrency),
    ]
    if policy is not None:
        policy_file = tmp_path / "policy.json"
        policy_file.write_text(json.dumps(policy), encoding="utf-8")
        cmd.extend(["--policy-file", str(policy_file)])
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.time() + 10.0
    while not port_file.exists():
        if proc.poll() is not None:
            raise RuntimeError(f"BusAccessServer exited: {proc.stderr.read()}")
        assert time.time() < deadline
        time.sleep(0.05)
    port = int(port_file.read_text("utf-8").strip())
    return {
        "proc": proc,
        "base_url": f"http://127.0.0.1:{port}",
        "service_token": service_token,
        "admin_token": admin_token,
        "delegation_secret": delegation_secret,
        "audit_log": audit_log,
        "revocation_file": revocation_file,
    }


def _mock_stats(srv) -> dict:
    req = urllib.request.Request(f"{srv['base_url']}/v1/mock/stats", headers={"Authorization": f"Bearer {srv['admin_token']}"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _configure_mock(srv, payload: dict) -> None:
    req = urllib.request.Request(
        f"{srv['base_url']}/v1/mock/configure",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {srv['admin_token']}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        assert json.loads(resp.read().decode("utf-8"))["ok"] is True


def _revoke_admin(srv, target_id: str) -> None:
    req = urllib.request.Request(
        f"{srv['base_url']}/v1/admin/revoke",
        data=json.dumps({"target_id": target_id}).encode("utf-8"),
        headers={"Authorization": f"Bearer {srv['admin_token']}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        assert json.loads(resp.read().decode("utf-8"))["ok"] is True


def _scope(descriptor: OperationDescriptor, params: dict, *, parent_id: str, delegation_id: str, max_calls: int = 5, deadline_offset_ms: int = 60_000, tool_revision: str = "0.2.0", program_sha256: str = "a" * 64, operation_revision: str | None = None, descriptor_sha256: str | None = None) -> DelegationScope:
    return DelegationScope(
        delegation_id=delegation_id,
        parent_execution_id=parent_id,
        user_id="gov-user",
        tool_id="gov-tool",
        tool_revision=tool_revision,
        program_sha256=program_sha256,
        operation_id=descriptor.operation_id,
        operation_revision=operation_revision or descriptor.revision,
        descriptor_sha256=descriptor_sha256 or descriptor.descriptor_sha256,
        allowed_objects=(params["sg_dev_id"],),
        allowed_metrics=(params["meas_type"],),
        allowed_data_sources=(params["data_source_id"],),
        window_start_ms=params["start_time_ms"],
        window_end_ms=params["end_time_ms"],
        deadline_epoch_ms=int(time.time() * 1000) + deadline_offset_ms,
        max_calls=max_calls,
    )


def test_edge_cases_and_size_boundaries(java_build, tmp_path):
    descriptor = OperationDescriptor.from_file(DESCRIPTOR_PATH)
    edge_doc = json.loads((FIXTURES_DIR / "edge-cases.json").read_text("utf-8"))
    srv = _start_server(java_build, tmp_path)
    try:
        client = BusAccessClient.remote(srv["base_url"], srv["service_token"], descriptor)
        for case_name, case_obj in edge_doc["cases"].items():
            params = case_obj["params"]
            parent_id = f"par-{case_name}"
            token = issue_delegation_token(
                srv["delegation_secret"],
                _scope(descriptor, params, parent_id=parent_id, delegation_id=f"del-{case_name}"),
            )
            if "expected_response" in case_obj:
                resp = client.invoke(
                    call_id=f"call-{case_name}",
                    parent_execution_id=parent_id,
                    delegation_token=token,
                    remaining_deadline_ms=5000,
                    params=params,
                )
                assert resp.completeness == case_obj["expected_response"]["completeness"]
                assert resp.source_status == case_obj["expected_response"]["source_status"]
                assert resp.completeness_reason == case_obj["expected_response"]["completeness_reason"]
                assert resp.payload.to_wire() == case_obj["expected_response"]["payload"]
            else:
                with pytest.raises(BusAccessError) as exc:
                    client.invoke(
                        call_id=f"call-{case_name}",
                        parent_execution_id=parent_id,
                        delegation_token=token,
                        remaining_deadline_ms=5000,
                        params=params,
                    )
                assert exc.value.category == case_obj["expected_error"]["category"]

            # Run the exact same edge-case through the Java client CLI for 1:1 parity.
            java_edge_tok = issue_delegation_token(
                srv["delegation_secret"],
                _scope(descriptor, params, parent_id=f"{parent_id}-java", delegation_id=f"del-{case_name}-java"),
            )
            subprocess.run(
                [
                    "java", "-cp", str(java_build["client_jar"]), "com.sgai.busaccess.VerifyCli",
                    "--mode", "remote",
                    "--url", srv["base_url"],
                    "--token", srv["service_token"],
                    "--parent-execution-id", f"{parent_id}-java",
                    "--delegation", java_edge_tok,
                    "--descriptor", str(DESCRIPTOR_PATH),
                    "--fixture", str(FIXTURES_DIR / "edge-cases.json"),
                    "--case", case_name,
                ],
                check=True,
                capture_output=True,
                text=True,
            )

        # Exact size boundary: 2,162,688 succeeds on both Python and Java; 2,162,689 fails server-side with zero payload
        base_params = dict(json.loads((FIXTURES_DIR / "success-measure.json").read_text("utf-8"))["params"])
        ok_params = dict(base_params, sg_dev_id="009000000001")
        over_params = dict(base_params, sg_dev_id="009000000002")
        _configure_mock(
            srv,
            {
                "behaviors": {
                    "009000000001": {"exact_envelope_bytes": 2_162_688},
                    "009000000002": {"exact_envelope_bytes": 2_162_689},
                }
            },
        )
        ok_tok = issue_delegation_token(srv["delegation_secret"], _scope(descriptor, ok_params, parent_id="par-sz-ok", delegation_id="del-sz-ok"))
        ok_resp = client.invoke(
            call_id="call-sz-ok",
            parent_execution_id="par-sz-ok",
            delegation_token=ok_tok,
            remaining_deadline_ms=5000,
            params=ok_params,
        )
        assert ok_resp.raw_wire_bytes == 2_162_688

        # Verify Java client also accepts exact 2,162,688 bytes
        java_sz_dir = tmp_path / "java-sz"
        java_sz_dir.mkdir()
        (java_sz_dir / "CheckSize.java").write_text(
            """
import com.sgai.busaccess.*;
import java.nio.file.Paths;
import java.util.*;
public class CheckSize {
    public static void main(String[] args) throws Exception {
        OperationDescriptor d = OperationDescriptor.fromFile(Paths.get(args[0]));
        BusAccessClient c = BusAccessClient.remote(args[1], args[2], d);
        Map<String, Object> p = new LinkedHashMap<String, Object>();
        p.put("sg_dev_id", "009000000001");
        p.put("meas_type", "11012001");
        p.put("data_source_id", "DS_SYN_01");
        p.put("start_time_ms", 1751328000000L);
        p.put("end_time_ms", 1751328900000L);
        p.put("data_type", 0);
        p.put("interval", 1);
        p.put("time_space", 5);
        BusAccessResponse r = c.invoke("java-sz-ok", "par-sz-ok", args[3], 5000L, p);
        if (r.getRawWireBytes() != 2162688 || !"complete".equals(r.getCompleteness())) {
            throw new AssertionError("Unexpected bytes/completeness: " + r.getRawWireBytes());
        }
    }
}
""",
            encoding="utf-8",
        )
        subprocess.run(
            ["javac", "--release", "8", "-encoding", "UTF-8", "-cp", str(java_build["client_jar"]), "-d", str(java_sz_dir), str(java_sz_dir / "CheckSize.java")],
            check=True,
        )
        subprocess.run(
            ["java", "-cp", f"{java_sz_dir}:{java_build['client_jar']}", "CheckSize", str(DESCRIPTOR_PATH), srv["base_url"], srv["service_token"], ok_tok],
            check=True,
        )

        over_tok = issue_delegation_token(srv["delegation_secret"], _scope(descriptor, over_params, parent_id="par-sz-over", delegation_id="del-sz-over"))
        with pytest.raises(BusAccessError) as over_exc:
            client.invoke(
                call_id="call-sz-over",
                parent_execution_id="par-sz-over",
                delegation_token=over_tok,
                remaining_deadline_ms=5000,
                params=over_params,
            )
        assert over_exc.value.category == "source_response_limit"

        over_fix_file = tmp_path / "sz-over.json"
        over_fix_file.write_text(
            json.dumps({
                "case_id": "sz-over",
                "params": over_params,
                "expected_error": {"category": "source_response_limit", "code": "source_response_limit"},
            }),
            encoding="utf-8",
        )
        subprocess.run(
            [
                "java", "-cp", str(java_build["client_jar"]), "com.sgai.busaccess.VerifyCli",
                "--mode", "remote",
                "--url", srv["base_url"],
                "--token", srv["service_token"],
                "--parent-execution-id", "par-sz-over",
                "--delegation", over_tok,
                "--descriptor", str(DESCRIPTOR_PATH),
                "--fixture", str(over_fix_file),
            ],
            check=True,
        )
    finally:
        srv["proc"].terminate()
        srv["proc"].wait(timeout=5)


def test_client_side_independent_response_size_cap(java_build, tmp_path):
    """Even if a misbehaving server emits 2,162,689 bytes, both Python and Java clients fail before JSON decode."""
    descriptor = OperationDescriptor.from_file(DESCRIPTOR_PATH)
    base_params = json.loads((FIXTURES_DIR / "success-measure.json").read_text("utf-8"))["params"]

    class OversizeHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            body = b'{"ok":true,"payload":"' + (b"x" * (2_162_689 - 24)) + b'"}'
            assert len(body) == 2_162_689
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), OversizeHandler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        url = f"http://127.0.0.1:{httpd.server_address[1]}"
        py_client = BusAccessClient.remote(url, "tok", descriptor)
        with pytest.raises(BusAccessError) as exc:
            py_client.invoke(
                call_id="c1",
                parent_execution_id="p1",
                delegation_token="ignored",
                remaining_deadline_ms=5000,
                params=base_params,
            )
        assert exc.value.category == "source_response_limit"

        fix_file = tmp_path / "client-over.json"
        fix_file.write_text(
            json.dumps({
                "case_id": "client-over",
                "params": base_params,
                "expected_error": {"category": "source_response_limit", "code": "source_response_limit"},
            }),
            encoding="utf-8",
        )
        subprocess.run(
            [
                "java", "-cp", str(java_build["client_jar"]), "com.sgai.busaccess.VerifyCli",
                "--mode", "remote",
                "--url", url,
                "--token", "tok",
                "--descriptor", str(DESCRIPTOR_PATH),
                "--fixture", str(fix_file),
            ],
            check=True,
        )
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_zero_source_call_rejections_and_queued_revocation_and_budget_and_audit(java_build, tmp_path):
    descriptor = OperationDescriptor.from_file(DESCRIPTOR_PATH)
    params = json.loads((FIXTURES_DIR / "success-measure.json").read_text("utf-8"))["params"]
    srv = _start_server(
        java_build,
        tmp_path,
        max_concurrency=1,
        policy={
            "allowed_tool_revisions": ["0.2.0"],
            "allowed_program_sha256s": ["a" * 64],
        },
    )
    try:
        client = BusAccessClient.remote(srv["base_url"], srv["service_token"], descriptor)

        # 1. Forged, missing, expired, wrong tool_revision, wrong program_sha256, wrong op rev, out-of-scope -> 0 source calls
        bad_tokens = [
            ("missing", "", "par-bad-1", params),
            ("forged", issue_delegation_token("wrong-secret-00000000", _scope(descriptor, params, parent_id="par-bad-2", delegation_id="del-bad-2")), "par-bad-2", params),
            ("expired", issue_delegation_token(srv["delegation_secret"], _scope(descriptor, params, parent_id="par-bad-3", delegation_id="del-bad-3", deadline_offset_ms=-1000)), "par-bad-3", params),
            ("wrong_tool_rev", issue_delegation_token(srv["delegation_secret"], _scope(descriptor, params, parent_id="par-bad-4", delegation_id="del-bad-4", tool_revision="9.9.9")), "par-bad-4", params),
            ("wrong_prog_sha", issue_delegation_token(srv["delegation_secret"], _scope(descriptor, params, parent_id="par-bad-5", delegation_id="del-bad-5", program_sha256="b" * 64)), "par-bad-5", params),
            ("wrong_op_rev", issue_delegation_token(srv["delegation_secret"], _scope(descriptor, params, parent_id="par-bad-6", delegation_id="del-bad-6", operation_revision="9.9.9")), "par-bad-6", params),
            ("wrong_desc_sha", issue_delegation_token(srv["delegation_secret"], _scope(descriptor, params, parent_id="par-bad-7", delegation_id="del-bad-7", descriptor_sha256="c" * 64)), "par-bad-7", params),
            ("wrong_object", issue_delegation_token(srv["delegation_secret"], _scope(descriptor, params, parent_id="par-bad-8", delegation_id="del-bad-8")), "par-bad-8", dict(params, sg_dev_id="000000000001")),
            ("wrong_window", issue_delegation_token(srv["delegation_secret"], _scope(descriptor, params, parent_id="par-bad-9", delegation_id="del-bad-9")), "par-bad-9", dict(params, end_time_ms=params["end_time_ms"] + 60_000)),
            ("parent_mismatch", issue_delegation_token(srv["delegation_secret"], _scope(descriptor, params, parent_id="par-other", delegation_id="del-bad-10")), "par-bad-10", params),
        ]
        for label, tok, par_id, p in bad_tokens:
            with pytest.raises(BusAccessError) as exc:
                client.invoke(call_id=f"bad-{label}", parent_execution_id=par_id, delegation_token=tok, remaining_deadline_ms=5000, params=p)
            assert exc.value.category in ("rejected", "version_incompatible"), f"{label}: {exc.value.category}"

        # Raw HTTP call injecting self-reported client limit fields still fails on wrong object (0 source calls)
        tamper_req = urllib.request.Request(
            f"{srv['base_url']}/v1/invoke",
            data=json.dumps({
                "call_id": "bad-self-report",
                "parent_execution_id": "par-bad-11",
                "delegation_token": issue_delegation_token(srv["delegation_secret"], _scope(descriptor, params, parent_id="par-bad-11", delegation_id="del-bad-11")),
                "operation_id": descriptor.operation_id,
                "operation_revision": descriptor.revision,
                "descriptor_sha256": descriptor.descriptor_sha256,
                "remaining_deadline_ms": 5000,
                "user_id": "superuser",
                "max_calls": 9999,
                "params": dict(params, sg_dev_id="000000000001"),
            }).encode("utf-8"),
            headers={"Authorization": f"Bearer {srv['service_token']}", "Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as http_exc:
            urllib.request.urlopen(tamper_req, timeout=5)
        assert http_exc.value.code == 403
        assert _mock_stats(srv)["source_call_count"] == 0

        # 2. Queued revocation test: Request A holds semaphore (delay_ms=500), Request B enters queue, B is revoked while queued -> total source calls == 1
        _configure_mock(srv, {"reset": True, "behaviors": {params["sg_dev_id"]: {"delay_ms": 500}}})
        tok_a = issue_delegation_token(srv["delegation_secret"], _scope(descriptor, params, parent_id="par-q-a", delegation_id="del-q-a"))
        tok_b = issue_delegation_token(srv["delegation_secret"], _scope(descriptor, params, parent_id="par-q-b", delegation_id="del-q-b"))

        results = {}

        def run_a():
            results["a"] = client.invoke(call_id="q-a", parent_execution_id="par-q-a", delegation_token=tok_a, remaining_deadline_ms=5000, params=params)

        def run_b():
            try:
                results["b"] = client.invoke(call_id="q-b", parent_execution_id="par-q-b", delegation_token=tok_b, remaining_deadline_ms=5000, params=params)
            except BusAccessError as e:
                results["b_err"] = e

        ta = threading.Thread(target=run_a)
        ta.start()
        time.sleep(0.08)
        tb = threading.Thread(target=run_b)
        tb.start()
        time.sleep(0.08)
        _revoke_admin(srv, "del-q-b")
        ta.join(timeout=10)
        tb.join(timeout=10)

        assert results["a"].completeness == "complete"
        assert results["b_err"].category == "rejected"
        assert results["b_err"].code == "delegation_revoked"
        assert _mock_stats(srv)["source_call_count"] == 1

        # Also test file-backed RevocationStore atomic write directly
        rev_store = RevocationStore(tmp_path / "standalone-revocations.json")
        assert rev_store.revoke("del-file-1") == ["del-file-1"]

        # 3. Two branches sharing max_calls=1 -> second branch rejected with 0 extra source calls
        _configure_mock(srv, {"reset": True})
        tok_shared_1 = issue_delegation_token(srv["delegation_secret"], _scope(descriptor, params, parent_id="par-shared", delegation_id="del-shared-1", max_calls=1))
        tok_shared_2 = issue_delegation_token(srv["delegation_secret"], _scope(descriptor, params, parent_id="par-shared", delegation_id="del-shared-2", max_calls=1))
        b1 = client.invoke(call_id="br-1", parent_execution_id="par-shared", delegation_token=tok_shared_1, remaining_deadline_ms=5000, params=params)
        assert b1.usage["budget_used"] == 1
        with pytest.raises(BusAccessError) as b2_err:
            client.invoke(call_id="br-2", parent_execution_id="par-shared", delegation_token=tok_shared_2, remaining_deadline_ms=5000, params=params)
        assert b2_err.value.category == "rejected"
        assert b2_err.value.code == "budget_exhausted"
        assert _mock_stats(srv)["source_call_count"] == 1

        # 4. Disconnect after send: called once, execution_unknown, budget remains reserved
        _configure_mock(srv, {"reset": True, "behaviors": {params["sg_dev_id"]: {"disconnect_after_send": True}}})
        tok_disc_1 = issue_delegation_token(srv["delegation_secret"], _scope(descriptor, params, parent_id="par-disc", delegation_id="del-disc-1", max_calls=1))
        tok_disc_2 = issue_delegation_token(srv["delegation_secret"], _scope(descriptor, params, parent_id="par-disc", delegation_id="del-disc-2", max_calls=1))
        with pytest.raises(BusAccessError) as disc_err:
            client.invoke(call_id="disc-1", parent_execution_id="par-disc", delegation_token=tok_disc_1, remaining_deadline_ms=5000, params=params)
        assert disc_err.value.category == "execution_unknown"
        assert _mock_stats(srv)["source_call_count"] == 1
        with pytest.raises(BusAccessError) as disc_b2:
            client.invoke(call_id="disc-2", parent_execution_id="par-disc", delegation_token=tok_disc_2, remaining_deadline_ms=5000, params=params)
        assert disc_b2.value.code == "budget_exhausted"
        assert _mock_stats(srv)["source_call_count"] == 1

        # 5. Audit log verification: contains required governance fields and NEVER secrets or raw payloads
        audit_text = srv["audit_log"].read_text(encoding="utf-8")
        lines = [json.loads(line) for line in audit_text.strip().splitlines()]
        assert len(lines) >= 14
        sample_entry = next(entry for entry in lines if entry["call_id"] == "br-1")
        for field in (
            "timestamp_ms", "call_id", "delegation_id", "parent_execution_id",
            "operation_id", "operation_revision", "descriptor_sha256", "sanitized_params",
            "queue_ms", "source_ms", "total_ms", "source_calls", "budget_used",
            "budget_limit", "status", "completeness", "error_category",
        ):
            assert field in sample_entry
        for forbidden in (
            srv["service_token"], srv["admin_token"], srv["delegation_secret"],
            tok_shared_1, "12.3400", "987654321098765432109876543210", "001234567890",
        ):
            assert forbidden not in audit_text
    finally:
        srv["proc"].terminate()
        srv["proc"].wait(timeout=5)


def test_compatibility_matrix_upgrade_freeze_and_rollback():
    matrix = load_compatibility_matrix(MATRIX_PATH)
    descriptor = OperationDescriptor.from_file(DESCRIPTOR_PATH)

    ok = verify_bundle_compatibility(
        matrix,
        {
            "operation_id": descriptor.operation_id,
            "operation_revision": descriptor.revision,
            "descriptor_sha256": descriptor.descriptor_sha256,
            "client_python_version": "0.2.0",
            "client_java_version": "0.2.0",
            "service_java_version": "0.2.0",
            "sdk_version": "synthetic_only",
            "affected_tools": ["akg.acline_loss"],
        },
    )
    assert ok.ok is True
    assert ok.bundle_id == "bus-access-p10-v0.2.0"

    # Incompatible SDK / revision upgrade must freeze tools instead of silent downgrade
    bad = verify_bundle_compatibility(
        matrix,
        {
            "operation_id": descriptor.operation_id,
            "operation_revision": "0.3.0-unverified",
            "descriptor_sha256": descriptor.descriptor_sha256,
            "client_python_version": "0.2.0",
            "client_java_version": "0.2.0",
            "service_java_version": "0.2.0",
            "sdk_version": "site-sdk-9.9",
            "affected_tools": ["akg.acline_loss"],
        },
    )
    assert bad.ok is False
    assert bad.status == "frozen_incompatible"
    assert bad.frozen_tools == ("akg.acline_loss",)

    rollback = select_rollback_bundle(
        matrix,
        operation_id=descriptor.operation_id,
        target_bundle_id="bus-access-p10-v0.2.0",
    )
    assert rollback["bundle_id"] == "bus-access-p10-v0.2.0"


def test_reflection_sdk_capture_raw_object_preserves_types_and_rejects_unknown(java_build, tmp_path):
    test_dir = tmp_path / "sdk-capture"
    test_dir.mkdir()
    (test_dir / "CheckCapture.java").write_text(
        """
import com.sgai.busaccess.*;
import com.sgai.busaccess.service.SourceInvoker;
import java.math.BigDecimal;
import java.math.BigInteger;
import java.util.*;
public class CheckCapture {
    public static void main(String[] args) {
        Map<Object, Object> innerKey = new LinkedHashMap<Object, Object>();
        innerKey.put("sgDevId", "00123");
        Map<Object, Object> root = new LinkedHashMap<Object, Object>();
        root.put(innerKey, Arrays.asList(
            new BigDecimal("12.3400"),
            new BigInteger("987654321098765432109876543210"),
            Long.valueOf(9223372036854775807L),
            Double.valueOf(-0.0d),
            Float.valueOf(Float.NaN)
        ));
        TypedValue tv = SourceInvoker.ReflectionSdkInvoker.captureRawObject(root);
        if (tv.kind() != TypedValue.Kind.TYPED_MAP_ENTRIES) {
            throw new AssertionError("Expected TYPED_MAP_ENTRIES");
        }
        TypedValue roundTrip = TypedValue.fromWireJson(JsonCodec.parse(JsonCodec.toJson(tv.toWireJson())));
        if (!tv.equals(roundTrip)) {
            throw new AssertionError("Round-trip mismatch");
        }
        try {
            SourceInvoker.ReflectionSdkInvoker.captureRawObject(new Object());
            throw new AssertionError("Should have rejected unknown Object");
        } catch (BusAccessException ex) {
            if (!"unsupported_type".equals(ex.getCategory())) {
                throw new AssertionError("Wrong category: " + ex.getCategory());
            }
        }
    }
}
""",
        encoding="utf-8",
    )
    cp = f"{java_build['service_classes']}:{java_build['client_classes']}"
    subprocess.run(
        ["javac", "--release", "8", "-encoding", "UTF-8", "-cp", cp, "-d", str(test_dir), str(test_dir / "CheckCapture.java")],
        check=True,
    )
    subprocess.run(["java", "-cp", f"{test_dir}:{cp}", "CheckCapture"], check=True)


def test_reflection_sdk_invoker_end_to_end_with_fake_sdk_jar(java_build, tmp_path):
    """Compile a synthetic fake-sdk.jar and test real BusAccessServer --mode sdk over HTTP."""
    from decimal import Decimal
    from sgai_bus_access import NonFinite, TypedMapEntries

    sdk_src = tmp_path / "fake-sdk-src"
    sdk_cls = tmp_path / "fake-sdk-cls"
    (sdk_src / "dcloud/common/InnerServiceBus").mkdir(parents=True)
    (sdk_src / "dcloud/common/api").mkdir(parents=True)
    (sdk_src / "dcloud/common/proxy").mkdir(parents=True)
    (sdk_src / "com/alibaba/fastjson/parser").mkdir(parents=True)
    sdk_cls.mkdir()

    (sdk_src / "com/alibaba/fastjson/parser/Feature.java").write_text(
        """package com.alibaba.fastjson.parser;
public enum Feature { OrderedField }
""",
        encoding="utf-8",
    )
    (sdk_src / "com/alibaba/fastjson/JSON.java").write_text(
        """package com.alibaba.fastjson;
import com.alibaba.fastjson.parser.Feature;
import java.util.*;
public class JSON {
    public static Object parse(String text, Feature... features) {
        Map<Object, Object> devKey = new LinkedHashMap<Object, Object>();
        devKey.put("sgDevId", "008800000005");
        Map<Object, Object> result = new LinkedHashMap<Object, Object>();
        result.put(devKey, Collections.emptyList());
        Map<String, Object> root = new LinkedHashMap<String, Object>();
        root.put("result", result);
        root.put("code", Integer.valueOf(200));
        root.put("message", "success");
        return root;
    }
}
""",
        encoding="utf-8",
    )

    (sdk_src / "dcloud/common/api/ServiceHead.java").write_text(
        """package dcloud.common.api;
public class ServiceHead {
    public final String domain, service, extra;
    public ServiceHead(String d, String s, String e) { this.domain = d; this.service = s; this.extra = e; }
}
""",
        encoding="utf-8",
    )
    (sdk_src / "dcloud/common/InnerServiceBus/ServiceBus.java").write_text(
        """package dcloud.common.InnerServiceBus;
public class ServiceBus {
    public void init() {}
    public Object locateService() { return new Object(); }
}
""",
        encoding="utf-8",
    )
    (sdk_src / "dcloud/common/proxy/DCloudOutProxy.java").write_text(
        """package dcloud.common.proxy;
import dcloud.common.api.ServiceHead;
import java.math.BigDecimal;
import java.math.BigInteger;
import java.util.*;

public class DCloudOutProxy {
    public static final class FakeResp {
        private final boolean success;
        private final Object retBody;
        private final String retCode;
        private final String errInfo;
        public FakeResp(boolean s, Object b, String c) { this(s, b, c, null); }
        public FakeResp(boolean s, Object b, String c, String e) { this.success = s; this.retBody = b; this.retCode = c; this.errInfo = e; }
        public boolean isIs_success() { return success; }
        public Object getRet_body() { return retBody; }
        public String getRet_code() { return retCode; }
        public String getErr_info() { return errInfo; }
    }

    public static FakeResp invoke(ServiceHead head, String encoded) {
        if (encoded.contains("008800000001")) {
            Map<Object, Object> key = new LinkedHashMap<Object, Object>();
            key.put("sgDevId", "008800000001");
            Map<Object, Object> body = new LinkedHashMap<Object, Object>();
            body.put(key, Arrays.asList(
                new BigDecimal("12.3400"),
                new BigInteger("987654321098765432109876543210"),
                Double.valueOf(-0.0d),
                Float.valueOf(Float.NaN)
            ));
            return new FakeResp(true, body, "200");
        }
        if (encoded.contains("008800000002")) {
            return new FakeResp(true, "{\\"completeness_hint\\":\\"complete\\",\\"val\\":99.5000,\\"i64\\":42,\\"big\\":987654321098765432109876543210}", "200");
        }
        if (encoded.contains("008800000003")) {
            return new FakeResp(false, "{\\"code\\":\\"5001\\"}", "5001");
        }
        if (encoded.contains("008800000004")) {
            try { Thread.sleep(1500L); } catch (InterruptedException ignored) {}
            return new FakeResp(true, "late", "200");
        }
        if (encoded.contains("008800000005")) {
            return new FakeResp(true, "{\\"result\\":{ {\\"sgDevId\\":\\"008800000005\\"}:[]},\\"code\\":200,\\"message\\":\\"success\\"}", null);
        }
        if (encoded.contains("008800000006")) {
            return new FakeResp(false, null, null, "4004:com.alibaba.dubbo.rpc.service.GenericException: NPE");
        }
        if (encoded.contains("008800000007")) {
            return new FakeResp(true, "{\\"code\\":5001,\\"message\\":\\"err\\"}", null);
        }
        return new FakeResp(false, null, "4003");
    }
}
""",
        encoding="utf-8",
    )
    sdk_sources = [str(p) for p in sdk_src.rglob("*.java")]
    subprocess.run(["javac", "--release", "8", "-encoding", "UTF-8", "-d", str(sdk_cls), *sdk_sources], check=True)
    fake_sdk_jar = tmp_path / "fake-sdk.jar"
    subprocess.run(["jar", "--create", "--file", str(fake_sdk_jar), "-C", str(sdk_cls), "."], check=True)

    descriptor = OperationDescriptor.from_file(DESCRIPTOR_PATH)
    base_params = json.loads((FIXTURES_DIR / "success-measure.json").read_text("utf-8"))["params"]
    service_token = "svc-sdk-token-123456"
    admin_token = "adm-sdk-token-123456"
    delegation_secret = "del-sdk-secret-key-123456"
    port_file = tmp_path / "sdk.port"
    audit_log = tmp_path / "sdk-audit.jsonl"

    cp = f"{java_build['service_classes']}:{java_build['client_classes']}:{fake_sdk_jar}"
    proc = subprocess.Popen(
        [
            "java", "-cp", cp, "com.sgai.busaccess.service.BusAccessServer",
            "--bind", "127.0.0.1",
            "--port", "0",
            "--port-file", str(port_file),
            "--mode", "sdk",
            "--descriptor", str(DESCRIPTOR_PATH),
            "--service-token", service_token,
            "--admin-token", admin_token,
            "--delegation-secret", delegation_secret,
            "--audit-log", str(audit_log),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.time() + 10.0
        while not port_file.exists():
            if proc.poll() is not None:
                raise RuntimeError(f"SDK server exited: {proc.stderr.read()}")
            assert time.time() < deadline
            time.sleep(0.05)
        port = int(port_file.read_text("utf-8").strip())
        client = BusAccessClient.remote(f"http://127.0.0.1:{port}", service_token, descriptor)

        # Case 1: raw Java Map ret_body -> lossless typed wire response
        p1 = dict(base_params, sg_dev_id="008800000001")
        r1 = client.invoke(
            call_id="sdk-1", parent_execution_id="par-sdk-1",
            delegation_token=issue_delegation_token(delegation_secret, _scope(descriptor, p1, parent_id="par-sdk-1", delegation_id="del-sdk-1")),
            remaining_deadline_ms=5000, params=p1,
        )
        assert r1.completeness == "unknown"
        host1 = r1.payload.as_host()
        assert isinstance(host1, TypedMapEntries)
        row_vals = host1.entries[0].value.as_host()
        assert row_vals[0] == Decimal("12.3400") and str(row_vals[0]) == "12.3400"
        assert row_vals[1] == 987654321098765432109876543210
        assert row_vals[2].is_negative_zero()
        assert row_vals[3] is NonFinite.NAN

        # Case 2: JSON String ret_body -> lossless parsed & completeness evaluated
        p2 = dict(base_params, sg_dev_id="008800000002")
        r2 = client.invoke(
            call_id="sdk-2", parent_execution_id="par-sdk-2",
            delegation_token=issue_delegation_token(delegation_secret, _scope(descriptor, p2, parent_id="par-sdk-2", delegation_id="del-sdk-2")),
            remaining_deadline_ms=5000, params=p2,
        )
        assert r2.completeness == "complete"
        h2 = {e.key.as_host(): e.value.as_host() for e in r2.payload.as_host().entries}
        assert h2["val"] == Decimal("99.5000") and str(h2["val"]) == "99.5000"
        assert h2["i64"] == 42
        assert h2["big"] == 987654321098765432109876543210

        # Case 3: isIs_success == false with getRet_code == "5001" -> mapped error
        p3 = dict(base_params, sg_dev_id="008800000003")
        with pytest.raises(BusAccessError) as err3:
            client.invoke(
                call_id="sdk-3", parent_execution_id="par-sdk-3",
                delegation_token=issue_delegation_token(delegation_secret, _scope(descriptor, p3, parent_id="par-sdk-3", delegation_id="del-sdk-3")),
                remaining_deadline_ms=5000, params=p3,
            )
        assert err3.value.category == "source_exception"
        assert err3.value.code == "source_measurement_unavailable"
        assert err3.value.source_code == "5001"

        # Case 4: slow SDK call exceeding delegation deadline_epoch_ms -> server returns execution_unknown and budget stays reserved
        p4 = dict(base_params, sg_dev_id="008800000004")
        with pytest.raises(BusAccessError) as err4:
            client.invoke(
                call_id="sdk-4a", parent_execution_id="par-sdk-4",
                delegation_token=issue_delegation_token(delegation_secret, _scope(descriptor, p4, parent_id="par-sdk-4", delegation_id="del-sdk-4a", max_calls=1, deadline_offset_ms=250)),
                remaining_deadline_ms=3000, params=p4,
            )
        assert err4.value.category == "execution_unknown"
        assert err4.value.code == "sdk_call_timeout_after_send"
        with pytest.raises(BusAccessError) as err4b:
            client.invoke(
                call_id="sdk-4b", parent_execution_id="par-sdk-4",
                delegation_token=issue_delegation_token(delegation_secret, _scope(descriptor, p4, parent_id="par-sdk-4", delegation_id="del-sdk-4b", max_calls=1)),
                remaining_deadline_ms=5000, params=p4,
            )
        assert err4b.value.code == "budget_exhausted"

        # Case 5: Fastjson non-strict JSONObject-as-key string -> ok_empty + unknown completeness
        p5 = dict(base_params, sg_dev_id="008800000005")
        r5 = client.invoke(
            call_id="sdk-5", parent_execution_id="par-sdk-5",
            delegation_token=issue_delegation_token(delegation_secret, _scope(descriptor, p5, parent_id="par-sdk-5", delegation_id="del-sdk-5")),
            remaining_deadline_ms=5000, params=p5,
        )
        assert r5.source_status == "ok_empty"
        assert r5.completeness == "unknown"

        # Case 6: ServiceResponse.getErr_info() prefix "4004:..." extracted when getRet_code() is null
        p6 = dict(base_params, sg_dev_id="008800000006")
        with pytest.raises(BusAccessError) as err6:
            client.invoke(
                call_id="sdk-6", parent_execution_id="par-sdk-6",
                delegation_token=issue_delegation_token(delegation_secret, _scope(descriptor, p6, parent_id="par-sdk-6", delegation_id="del-sdk-6")),
                remaining_deadline_ms=5000, params=p6,
            )
        assert err6.value.category == "source_exception"
        assert err6.value.source_code == "4004"

        # Case 7: Inner non-200 JSON code inside isIs_success=true mapped to source_exception
        p7 = dict(base_params, sg_dev_id="008800000007")
        with pytest.raises(BusAccessError) as err7:
            client.invoke(
                call_id="sdk-7", parent_execution_id="par-sdk-7",
                delegation_token=issue_delegation_token(delegation_secret, _scope(descriptor, p7, parent_id="par-sdk-7", delegation_id="del-sdk-7")),
                remaining_deadline_ms=5000, params=p7,
            )
        assert err7.value.category == "source_exception"
        assert err7.value.code == "source_measurement_unavailable"
        assert err7.value.source_code == "5001"
    finally:
        proc.terminate()
        proc.wait(timeout=5)

