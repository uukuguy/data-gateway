"""P10.1 offline contract tests: schema, lossless typed values, cross-language live mock, replay, and isolated build."""

from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import urllib.request

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVICE_DIR = ROOT / "services/national-bus-access"
DESCRIPTOR_PATH = SERVICE_DIR / "descriptors/acline-dev-measure-synthetic-v1.json"
SCHEMA_PATH = SERVICE_DIR / "descriptors/operation-descriptor.schema.json"
FIXTURES_DIR = SERVICE_DIR / "fixtures/acline-dev-measure-synthetic-v1"

sys.path.insert(0, str(SERVICE_DIR / "python-client/src"))
sys.path.insert(0, str(ROOT / "src"))

from data_gateway.bus_access_delegation import DelegationScope, issue_delegation_token
from sgai_bus_access import (
    BusAccessClient,
    BusAccessError,
    FloatBits,
    NonFinite,
    OperationDescriptor,
    TypedMapEntries,
    TypedMapEntry,
    TypedValue,
)
from sgai_bus_access.typed_value import loads_strict_json


@pytest.fixture(scope="module")
def built_jars(tmp_path_factory):
    out = tmp_path_factory.mktemp("p10-jars")
    client_classes = out / "client-classes"
    service_classes = out / "service-classes"
    client_classes.mkdir()
    service_classes.mkdir()

    client_sources = sorted(str(p) for p in (SERVICE_DIR / "java/client/src/com/sgai/busaccess").glob("*.java"))
    service_sources = sorted(str(p) for p in (SERVICE_DIR / "java/service/src/com/sgai/busaccess/service").glob("*.java"))

    subprocess.run(
        ["javac", "--release", "8", "-encoding", "UTF-8", "-d", str(client_classes), *client_sources],
        check=True,
    )
    subprocess.run(
        ["javac", "--release", "8", "-encoding", "UTF-8", "-cp", str(client_classes), "-d", str(service_classes), *service_sources],
        check=True,
    )
    client_jar = out / "bus-access-client.jar"
    subprocess.run(["jar", "--create", "--file", str(client_jar), "-C", str(client_classes), "."], check=True)
    return {"client_jar": client_jar, "client_classes": client_classes, "service_classes": service_classes}


def _sign(secret: str, descriptor: OperationDescriptor, params: dict, parent_id: str, delegation_id: str) -> str:
    return issue_delegation_token(
        secret,
        DelegationScope(
            delegation_id=delegation_id,
            parent_execution_id=parent_id,
            user_id="p10-contract-tester",
            tool_id="acline-tool",
            tool_revision="0.2.0",
            program_sha256="a" * 64,
            operation_id=descriptor.operation_id,
            operation_revision=descriptor.revision,
            descriptor_sha256=descriptor.descriptor_sha256,
            allowed_objects=(params["sg_dev_id"],),
            allowed_metrics=(params["meas_type"],),
            allowed_data_sources=(params["data_source_id"],),
            window_start_ms=params["start_time_ms"],
            window_end_ms=params["end_time_ms"],
            deadline_epoch_ms=int(time.time() * 1000) + 60_000,
            max_calls=10,
        ),
    )


def test_descriptor_schema_and_sha256():
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    raw = json.loads(DESCRIPTOR_PATH.read_text(encoding="utf-8"))
    jsonschema.validate(raw, schema)

    desc = OperationDescriptor.from_file(DESCRIPTOR_PATH)
    assert desc.operation_id == "national_bus.acline_dev_measure.read"
    assert desc.maturity == "synthetic"
    assert desc.max_response_bytes == 2_162_688

    tampered = dict(raw)
    tampered["revision"] = "9.9.9"
    with pytest.raises(ValueError, match="sha256 mismatch"):
        OperationDescriptor.from_dict(tampered)


def test_typed_value_lossless_roundtrip_and_rejections():
    struct_key = TypedValue.of_map_entries([TypedMapEntry(TypedValue.of_string("sgDevId"), TypedValue.of_string("00123"))])
    sample = TypedValue.of_map_entries([
        TypedMapEntry(TypedValue.of_string("dec_trail"), TypedValue.of_decimal_text("12.3400")),
        TypedMapEntry(TypedValue.of_string("dec_exp"), TypedValue.of_decimal_text("1.50E+3")),
        TypedMapEntry(TypedValue.of_string("i64_max"), TypedValue.of_int64(9223372036854775807)),
        TypedMapEntry(TypedValue.of_string("i64_min"), TypedValue.of_int64(-9223372036854775808)),
        TypedMapEntry(TypedValue.of_string("big"), TypedValue.of_bigint(987654321098765432109876543210)),
        TypedMapEntry(TypedValue.of_string("f32_neg0"), TypedValue.of_float32(-0.0)),
        TypedMapEntry(TypedValue.of_string("f64_neg0"), TypedValue.of_float64(-0.0)),
        TypedMapEntry(TypedValue.of_string("nan_enum"), TypedValue.of_non_finite(NonFinite.NAN, "float64")),
        TypedMapEntry(TypedValue.of_string("nan_text"), TypedValue.of_string("NaN")),
        TypedMapEntry(TypedValue.of_string("explicit_null"), TypedValue.of_null()),
        TypedMapEntry(struct_key, TypedValue.of_array([TypedValue.of_bool(True), TypedValue.of_unrecoverable("Object", "lost")])),
    ])
    wire_json = json.dumps(sample.to_wire(), ensure_ascii=False, separators=(",", ":"))
    decoded = TypedValue.from_wire(loads_strict_json(wire_json))
    assert decoded == sample

    host = decoded.as_host()
    assert isinstance(host, TypedMapEntries)
    by_key = {e.key.as_host(): e.value.as_host() for e in host.entries}
    assert by_key["dec_trail"] == Decimal("12.3400")
    assert str(by_key["dec_trail"]) == "12.3400"
    assert by_key["dec_exp"] == Decimal("1.50E+3")
    assert by_key["i64_max"] == 9223372036854775807
    assert by_key["big"] == 987654321098765432109876543210
    assert isinstance(by_key["f32_neg0"], FloatBits) and by_key["f32_neg0"].is_negative_zero()
    assert isinstance(by_key["f64_neg0"], FloatBits) and by_key["f64_neg0"].is_negative_zero()
    assert by_key["nan_enum"] is NonFinite.NAN
    assert by_key["nan_text"] == "NaN"
    assert by_key["explicit_null"] is None
    assert "missing_key" not in by_key

    # Reject bare JSON numbers, untagged objects, and unknown tags
    for bad in (
        loads_strict_json("42"),
        loads_strict_json("1.25"),
        loads_strict_json('{"foo":"bar"}'),
        loads_strict_json('{"type":"vendor_secret","value":"x"}'),
        loads_strict_json('{"type":"int64","value":"9223372036854775808"}'),
    ):
        with pytest.raises(BusAccessError) as exc_info:
            TypedValue.from_wire(bad)
        assert exc_info.value.category == "unsupported_type"

    with pytest.raises(BusAccessError) as exc_const:
        loads_strict_json("NaN")
    assert exc_const.value.category == "unsupported_type"


def test_cross_language_live_mock_and_replay(built_jars, tmp_path):
    descriptor = OperationDescriptor.from_file(DESCRIPTOR_PATH)
    success_fix = json.loads((FIXTURES_DIR / "success-measure.json").read_text("utf-8"))
    error_fix = json.loads((FIXTURES_DIR / "source-exception.json").read_text("utf-8"))

    service_token = "svc-p10-contract-token"
    admin_token = "adm-p10-contract-token"
    delegation_secret = "del-p10-contract-secret-0123"
    port_file = tmp_path / "server.port"
    audit_log = tmp_path / "audit.jsonl"

    cp = f"{built_jars['service_classes']}:{built_jars['client_classes']}"
    proc = subprocess.Popen(
        [
            "java",
            "-cp",
            cp,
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
                raise RuntimeError(f"Java server exited: {proc.stderr.read()}")
            assert time.time() < deadline
            time.sleep(0.05)
        port = int(port_file.read_text("utf-8").strip())
        base_url = f"http://127.0.0.1:{port}"

        # Python remote client: capabilities + success + error
        py_client = BusAccessClient.remote(base_url, service_token, descriptor)
        caps = py_client.fetch_capabilities()
        assert caps["descriptor_sha256"] == descriptor.descriptor_sha256

        py_ok = py_client.invoke(
            call_id="py-ok-1",
            parent_execution_id="par-py-ok",
            delegation_token=_sign(delegation_secret, descriptor, success_fix["params"], "par-py-ok", "del-py-ok"),
            remaining_deadline_ms=5000,
            params=success_fix["params"],
        )
        assert py_ok.completeness == "complete"
        assert py_ok.payload.to_wire() == success_fix["expected_response"]["payload"]

        with pytest.raises(BusAccessError) as py_err:
            py_client.invoke(
                call_id="py-err-1",
                parent_execution_id="par-py-err",
                delegation_token=_sign(delegation_secret, descriptor, error_fix["params"], "par-py-err", "del-py-err"),
                remaining_deadline_ms=5000,
                params=error_fix["params"],
            )
        assert py_err.value.category == "source_exception"
        assert py_err.value.code == "source_measurement_unavailable"
        assert py_err.value.source_code == "5001"

        # Java remote client against the SAME BusAccessServer instance
        java_ok_out = tmp_path / "java-ok.json"
        java_ok_proc = subprocess.run(
            [
                "java", "-cp", str(built_jars["client_jar"]), "com.sgai.busaccess.VerifyCli",
                "--mode", "remote",
                "--url", base_url,
                "--token", service_token,
                "--parent-execution-id", "par-java-ok",
                "--delegation", _sign(delegation_secret, descriptor, success_fix["params"], "par-java-ok", "del-java-ok"),
                "--descriptor", str(DESCRIPTOR_PATH),
                "--fixture", str(FIXTURES_DIR / "success-measure.json"),
                "--output", str(java_ok_out),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        java_ok = json.loads(java_ok_out.read_text("utf-8"))
        assert java_ok["passed"] is True
        assert java_ok["payload"] == py_ok.payload.to_wire()

        subprocess.run(
            [
                "java", "-cp", str(built_jars["client_jar"]), "com.sgai.busaccess.VerifyCli",
                "--mode", "remote",
                "--url", base_url,
                "--token", service_token,
                "--parent-execution-id", "par-java-err",
                "--delegation", _sign(delegation_secret, descriptor, error_fix["params"], "par-java-err", "del-java-err"),
                "--descriptor", str(DESCRIPTOR_PATH),
                "--fixture", str(FIXTURES_DIR / "source-exception.json"),
            ],
            check=True,
            capture_output=True,
            text=True,
        )

        # Verify recorded wire requests match expected_wire_request field-for-field & count == 4
        req = urllib.request.Request(f"{base_url}/v1/mock/stats", headers={"Authorization": f"Bearer {admin_token}"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            stats = json.loads(resp.read().decode("utf-8"))
        assert stats["source_call_count"] == 4
        expected_wires = [
            success_fix["expected_wire_request"],
            error_fix["expected_wire_request"],
            success_fix["expected_wire_request"],
            error_fix["expected_wire_request"],
        ]
        for actual, expected in zip(stats["wire_requests"], expected_wires):
            for k in ("service", "method", "params", "encoded"):
                assert actual[k] == expected[k]
    finally:
        proc.terminate()
        proc.wait(timeout=5)

    # Standalone replay in Python & Java with zero server running
    py_replay = BusAccessClient.replay(FIXTURES_DIR / "replay-store.json", descriptor)
    r_ok = py_replay.invoke(
        call_id="rep-ok",
        parent_execution_id="par-rep",
        delegation_token="",
        remaining_deadline_ms=5000,
        params=success_fix["params"],
    )
    assert r_ok.execution_mode == "replay"
    assert r_ok.usage["source_calls"] == 0
    assert r_ok.payload.to_wire() == success_fix["expected_response"]["payload"]

    with pytest.raises(BusAccessError) as r_err:
        py_replay.invoke(
            call_id="rep-err",
            parent_execution_id="par-rep",
            delegation_token="",
            remaining_deadline_ms=5000,
            params=error_fix["params"],
        )
    assert r_err.value.category == "source_exception"
    assert r_err.value.source_code == "5001"

    miss_params = dict(success_fix["params"], sg_dev_id="000000000888")
    with pytest.raises(BusAccessError) as r_miss:
        py_replay.invoke(
            call_id="rep-miss",
            parent_execution_id="par-rep",
            delegation_token="",
            remaining_deadline_ms=5000,
            params=miss_params,
        )
    assert r_miss.value.category == "replay_miss"

    # Java replay hit & miss
    subprocess.run(
        [
            "java", "-cp", str(built_jars["client_jar"]), "com.sgai.busaccess.VerifyCli",
            "--mode", "replay",
            "--descriptor", str(DESCRIPTOR_PATH),
            "--fixture", str(FIXTURES_DIR / "success-measure.json"),
            "--replay-store", str(FIXTURES_DIR / "replay-store.json"),
        ],
        check=True,
    )
    miss_fix = tmp_path / "miss.json"
    miss_fix.write_text(json.dumps({"case_id": "miss", "params": miss_params, "expected_error": {"category": "replay_miss", "code": "replay_miss"}}), encoding="utf-8")
    subprocess.run(
        [
            "java", "-cp", str(built_jars["client_jar"]), "com.sgai.busaccess.VerifyCli",
            "--mode", "replay",
            "--descriptor", str(DESCRIPTOR_PATH),
            "--fixture", str(miss_fix),
            "--replay-store", str(FIXTURES_DIR / "replay-store.json"),
        ],
        check=True,
    )


def test_release_script_isolated_verification(tmp_path):
    out_dir = tmp_path / "release-out"
    res = subprocess.run(
        [sys.executable, str(ROOT / "scripts/build_bus_access_release.py"), "--output", str(out_dir), "--verify-isolated"],
        check=True,
        capture_output=True,
        text=True,
    )
    payload = json.loads(res.stdout)
    assert payload["isolated_verification"]["passed"] is True
    assert payload["isolated_verification"]["source_call_count"] == 4
    files = payload["manifest"]["files"]
    assert "artifacts/bus-access-client-0.2.0.jar" in files
    assert "artifacts/sgai_bus_access_client-0.2.0-py3-none-any.whl" in files
    assert "artifacts/.gitignore" not in files
