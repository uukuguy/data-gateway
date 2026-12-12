"""Negative controls for per-subject, per-call retained evidence."""

import pytest

from scripts.check_capstone_shared_session import CALL, EXECUTE, verify


@pytest.mark.parametrize("rejected", [False, True])
def test_receipt_and_evidence_must_describe_the_same_execution(rejected):
    status = "error" if rejected else "ok"
    phases = [dict(stage="tool.execute", status=status)]
    if not rejected:
        phases.append(dict(stage="upstream.mcp", status="ok"))
    receipt = dict(
        state="observed",
        client_call_id=CALL,
        request_id="fixture-request",
        tool=EXECUTE,
        observed_status=status,
        phases=phases,
        phase_read_status="retained",
        error_code="authorization_view_changed" if rejected else None,
        truncated=False,
    )
    stages = ["gateway.call", *(p["stage"] for p in phases)]
    records = [dict(event="started", stage=s) for s in stages]
    records += [
        dict(
            event="finished",
            stage=s,
            message="授权范围已变更" if rejected else "阶段结束",
        )
        for s in reversed(stages)
    ]
    logs = dict(
        log_read_status="retained", truncated=False, next_cursor=None, records=records
    )
    evidence = dict(
        evidence_status="retained",
        observed_status=status,
        truncated=False,
        first_confirmed_anomaly=dict(
            component="gateway",
            stage_category="execute",
            error_category="access_denied",
        )
        if rejected
        else None,
    )
    verify(receipt, logs, evidence, rejected=rejected)
    for target, key, value in (
        (receipt, "client_call_id", "unrelated"),
        (receipt, "phases", phases + [dict(stage="upstream.mcp", status="ok")]),
        (logs, "records", records[:-1]),
        (logs, "next_cursor", "more"),
        (evidence, "truncated", True),
        (evidence, "observed_status", "unknown"),
        (
            evidence,
            "first_confirmed_anomaly",
            dict(
                component="gateway", stage_category="execute", error_category="unknown"
            ),
        ),
        (logs, "extra", receipt["request_id"]),
    ):
        with pytest.MonkeyPatch.context() as patch:
            patch.setitem(target, key, value)
            with pytest.raises(AssertionError):
                verify(receipt, logs, evidence, rejected=rejected)
