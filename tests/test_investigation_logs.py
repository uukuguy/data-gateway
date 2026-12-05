import json

import pytest

from data_gateway.investigation_logs import read_logs
from data_gateway.investigation import InvestigationError


def test_scoped_logs_paginate_and_omit_raw_messages(tmp_path):
    path = tmp_path / "calls.jsonl"
    rows = [
        {"request_id": "request-a", "at": "2026-11-25T01:00:00+00:00", "span_id": "one", "event": "started"},
        {"request_id": "request-b", "at": "2026-11-25T01:00:01+00:00", "span_id": "two", "event": "finished"},
        {"request_id": "request-a", "at": "2026-11-25T01:00:02+00:00", "span_id": "one", "event": "finished",
         "stage": "database.read", "status": "failed", "error_code": "query_timeout",
         "message": "secret bearer and SQL", "exception_chain": ["TimeoutError", "OSError"]},
    ]
    path.write_text("\n".join(map(json.dumps, rows)) + "\n")
    page = read_logs(path, "request-a", "bound-a", limit=1)
    assert len(page["records"]) == 1 and page["next_cursor"]
    following = read_logs(path, "request-a", "bound-a", cursor=page["next_cursor"])
    assert following["records"][0]["message"] == "查询超时"
    assert following["records"][0]["exception_chain"] == ["TimeoutError", "OSError"]
    assert "secret" not in str(following)
    assert "request-b" not in str(following)
    with pytest.raises(InvestigationError, match="receipt_not_visible"):
        read_logs(path, "request-a", "bound-b", cursor=page["next_cursor"], limit=1)


def test_retained_cursor_survives_rotation_but_reports_evicted_anchor(tmp_path):
    path = tmp_path / "calls.jsonl"
    rows = [{"request_id": "request-a", "at": f"2026-11-25T01:00:0{i}+00:00",
             "span_id": f"span-{i}", "event": "started"} for i in range(3)]
    path.write_text("\n".join(map(json.dumps, rows)) + "\n")
    before = read_logs(path, "request-a", "owner", limit=1)
    rotated = tmp_path / "calls.jsonl.1"
    path.rename(rotated)
    restored = read_logs(path, "request-a", "owner", cursor=before["next_cursor"])
    assert len(restored["records"]) == 2
    context = read_logs(path, "request-a", "owner", around_record_ref=restored["records"][0]["record_ref"],
                        limit=3)
    assert len(context["records"]) == 3
    with pytest.raises(InvestigationError, match="log_cursor_unavailable"):
        read_logs(path, "request-a", "owner", cursor=before["next_cursor"], max_events=1)
    assert read_logs(path, "request-a", "owner", max_events=1)["truncated"]
    assert read_logs(path, "invisible-by-retention", "owner")["log_read_status"] == "not_observed"


def test_emitted_exception_chain_excludes_exception_text(tmp_path):
    from data_gateway.diagnostics import Diagnostics, span

    path = tmp_path / "calls.jsonl"
    sink = Diagnostics(path)
    with pytest.raises(TimeoutError):
        with sink.call("synthetic_fixture") as trace:
            with span("database.read"):
                try:
                    raise OSError("fixture password must never be copied")
                except OSError as cause:
                    raise TimeoutError("fixture SQL must never be copied") from cause
    sink.close()
    projection = read_logs(path, trace["request_id"], "fixture-owner", severity="error")
    assert projection["records"][0]["exception_chain"] == ["TimeoutError", "OSError"]
    assert "fixture password" not in path.read_text()
    assert "fixture SQL" not in str(projection)


def test_log_contract_and_synthetic_examples(monkeypatch):
    from pathlib import Path

    from jsonschema import Draft202012Validator
    from data_gateway.investigation_logs import log_contract

    monkeypatch.delenv("DATA_GATEWAY_INVESTIGATION_EXPORT", raising=False)
    directory = Path(__file__).resolve().parents[1] / "docs/integration/gateway-investigation-v1"
    contract = json.loads((directory / "log-contract.json").read_text())
    assert contract == log_contract()
    synthetic = json.loads((directory / "synthetic-logs.json").read_text())
    for example in synthetic["cases"]:
        Draft202012Validator(contract["schemas"]["LogRequest"]).validate(example["request"])
        name = "LogPage" if example["expected_http_status"] == 200 else "ErrorResponse"
        Draft202012Validator(contract["schemas"][name]).validate(example["response"])
