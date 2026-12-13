import json

from data_gateway.investigation_evidence import project_evidence


def test_projection_excludes_raw_values_and_requires_structured_failure(tmp_path):
    path = tmp_path / "calls.jsonl"
    rows = [
        dict(at="2026-11-26T00:00:00Z", request_id="raw-id", event="started", stage="database.read"),
        dict(at="2026-11-26T00:00:01Z", request_id="raw-id", event="finished",
             stage="database.read", status="error", error_code="query_timeout", sql="private SQL"),
    ]
    path.write_text("\n".join(map(json.dumps, rows)))
    receipt = {"request_id": "raw-id", "observed_status": "error"}
    projection = project_evidence(path, receipt)
    assert projection["first_confirmed_anomaly"] == {
        "component": "database", "stage_category": "read",
        "observed_status": "error", "error_category": "timeout",
    }
    assert "raw-id" not in json.dumps(projection) and "private SQL" not in json.dumps(projection)
    path.unlink()
    assert project_evidence(path, receipt)["evidence_status"] == "missing"
    assert project_evidence(path, {"request_id": None, "observed_status": None})["observed_status"] == "unknown"


def test_truncation_suppresses_first_anomaly(tmp_path):
    path = tmp_path / "calls.jsonl"
    event = dict(at="2026-11-26T00:00:01Z", request_id="request", event="finished",
                 stage="provider.execute", status="failed", error_code="unclassified")
    path.write_text("invalid json\n" + json.dumps(event))
    projection = project_evidence(path, {"request_id": "request", "observed_status": "failed"})
    assert projection["evidence_status"] == "retained"
    assert projection["truncated"] and projection["first_confirmed_anomaly"] is None


def test_changed_authorization_is_classified_without_leaking_access_details(tmp_path):
    from data_gateway.investigation_logs import read_logs

    path = tmp_path / "calls.jsonl"
    event = dict(at="2026-11-26T00:00:01Z", request_id="request", event="finished",
                 stage="tool.execute", status="failed", error_code="authorization_view_changed",
                 message="private subject and grant")
    path.write_text(json.dumps(event))
    projection = project_evidence(path, {"request_id": "request", "observed_status": "error"})
    assert projection["first_confirmed_anomaly"]["error_category"] == "access_denied"
    logs = read_logs(path, "request", "binding")
    assert "授权" in logs["records"][0]["message"]
    assert "private subject" not in json.dumps([projection, logs])


def test_required_environment_unavailable_is_sanitized(tmp_path):
    from data_gateway.investigation_logs import read_logs

    path = tmp_path / "calls.jsonl"
    for code, wording in [
        ("source_changed", "来源版本已变化"),
        ("source_revision_mismatch", "来源版本与请求不匹配"),
        ("source_revision_unavailable", "保留版本约束"),
        ("schema_unavailable", "无法读取表结构"),
        ("schema_recheck_failed", "核对原请求状态"),
        ("query_rows_discarded_source_changed", "来源或结构变化"),
        ("query_rows_discarded_schema_unverified", "结构复核失败"),
        ("region_source_changed", "区域目录来源已变化"),
        ("source_instance_mismatch", "数据来源实例不匹配"),
        ("service_instance_mismatch", "服务实例不匹配"),
        ("data_environment_mismatch", "数据环境不匹配"),
        ("data_environment_unknown", "未声明数据环境"),
    ]:
        event = dict(at="2026-12-13T01:00:00Z", request_id="request", event="finished",
                     stage="tool.execute", status="error", error_code=code,
                     message="private", scope={"actual": "private"})
        path.write_text(json.dumps(event))
        evidence = project_evidence(path, {"request_id": "request", "observed_status": "error"})
        logs = read_logs(path, "request", "binding")
        assert evidence["first_confirmed_anomaly"]["error_category"] == "source_unavailable"
        assert wording in logs["records"][0]["message"]
        assert "private" not in json.dumps([evidence, logs])
        assert code not in json.dumps(evidence)


def test_required_read_constraints_are_input_validation(tmp_path):
    from data_gateway.investigation_logs import read_logs

    path = tmp_path / "calls.jsonl"
    path.write_text(json.dumps(dict(
        at="2026-12-13T01:00:00Z", request_id="request", event="finished",
        stage="tool.execute", status="error", error_code="read_constraints_required",
        message="private", scope={"missing": ["private"]},
    )))
    evidence = project_evidence(path, {"request_id": "request", "observed_status": "error"})
    logs = read_logs(path, "request", "binding")
    assert evidence["first_confirmed_anomaly"]["error_category"] == "input_validation"
    assert "补齐环境" in logs["records"][0]["message"]
    assert "private" not in json.dumps([logs, evidence])
