import hashlib
import json
import subprocess

import pytest

from scripts import check_capstone_suite as suite


def test_suite_includes_only_disposable_scenarios():
    cases = list(suite.scenarios())
    assert len(cases) == len({case.name for case in cases}) == 19
    assert {case.receipt for case in cases if case.cache_seconds == 120} == {
        "receipt-loss",
        "shared-session",
    }
    for case in cases:
        baseline = suite.BASELINES / f"capstone-{case.receipt}.json"
        document = json.loads(baseline.read_bytes())
        for row in document if isinstance(document, list) else [document]:
            assert "synthetic" in row["scope"]
            assert row.get("model_called", row.get("language_model_called")) is False
        assert (suite.ROOT / "scripts" / f"check_capstone_{case.module}.py").is_file()


@pytest.mark.parametrize(
    "body,code,status",
    [
        (b'{"ok": true}', 0, "passed"),
        (b'{"ok": 1}', 0, "receipt_mismatch"),
        (b'{"ok":true,"private":42}', 0, "receipt_mismatch"),
        (b'{"ok":true,"ok":true}', 0, "invalid_receipt"),
        (b'{"ok":NaN}', 0, "invalid_receipt"),
        (b"private content", 0, "invalid_receipt"),
        (b'{"ok":true}', 1, "driver_failed"),
    ],
)
def test_match_strictly_without_exporting_child_data(
    tmp_path, monkeypatch, body, code, status
):
    monkeypatch.setattr(suite, "BASELINES", tmp_path)
    (tmp_path / "capstone-example.json").write_text('{"ok":true}')
    monkeypatch.setenv("DATA_GATEWAY_ACCESS_FILE", "private")
    monkeypatch.setenv("MCP_AUTH_FIXTURE", "private")

    def run(command, *, env, **options):
        assert "DATA_GATEWAY_ACCESS_FILE" not in env and "MCP_AUTH_FIXTURE" not in env
        assert env["DATA_GATEWAY_UPSTREAM_CATALOG_CACHE_SECONDS"] == "120"
        return subprocess.CompletedProcess(command, code, body, b"private error")

    monkeypatch.setattr(subprocess, "run", run)
    report = suite.check(
        suite.Scenario("example", "example", cache_seconds=120), tmp_path
    )
    assert report["status"] == status
    assert ("receipt_sha256" in report) == (status == "passed")
    assert "private" not in json.dumps(report)


def test_missing_baseline_and_timeout_do_not_skip_other_cases(tmp_path, monkeypatch):
    monkeypatch.setattr(suite, "BASELINES", tmp_path)
    (tmp_path / "capstone-navigation.json").write_text('{"ok":true}')

    def timeout(command, **kwargs):
        raise subprocess.TimeoutExpired(command, 180)

    monkeypatch.setattr(subprocess, "run", timeout)
    report = suite.suite(tmp_path / "packages/capstone-agent/src")
    assert_fixed_script_scope(report)
    assert report["failed"] == 19 and report["passed"] == 0
    assert report["cases"][0]["status"] == "timeout"
    assert report["cases"][-1]["status"] == "invalid_baseline"


def test_published_suite_matches_each_sanitized_receipt():
    summary = json.loads((suite.BASELINES / "capstone-suite.json").read_bytes())
    assert_fixed_script_scope(summary)
    cases = list(suite.scenarios())
    assert summary["passed"] == len(cases) and summary["failed"] == 0
    for case, entry in zip(cases, summary["cases"], strict=True):
        assert entry["name"] == case.name and entry["status"] == "passed"
        assert entry["catalog_cache_seconds"] == case.cache_seconds
        receipt = suite.BASELINES / f"capstone-{case.receipt}.json"
        digest = hashlib.sha256(suite.canonical(receipt.read_bytes())).hexdigest()
        assert entry["receipt_sha256"] == digest, case.name


def assert_fixed_script_scope(report):
    assert report["scope"] == "isolated_capstone_http"
    assert report["driver"] == "fixed_script"
    for key in (
        "model_evaluated",
        "autonomous_planning_verified",
        "business_answer_verified",
        "production_verified",
    ):
        assert report[key] is False


def test_discovery_replay_checks_counts_without_claiming_coverage():
    receipt = json.loads(
        (suite.BASELINES / "capstone-discovery-replay.json").read_bytes()
    )
    assert receipt["counted_field_context_verified"] is True
    assert receipt["offline_window_counts_matched"] is True
    assert receipt["equal_sum_missing_null_stopped"] is True
    assert receipt["coverage_verified"] is False
    assert receipt["independent_source_verified"] is False
    audit = receipt["execution"]
    assert audit["matched_events"] == 6 * audit["matched_calls"]
