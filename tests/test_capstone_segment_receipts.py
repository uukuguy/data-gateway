"""Negative controls for segment identity and execution trace verification."""

import pytest

from scripts.check_capstone_segment_receipts import EDGES, verify_business, verify_trace


def trace():
    stages = ["tool.execute", "database.read", "statistics.aggregate"]
    receipt = dict(
        state="observed",
        observed_status="partial",
        phase_read_status="retained",
        truncated=False,
        automatic_retry=False,
        phases=[dict(stage=s) for s in stages],
    )
    records = []
    for event, order in [
        ("started", ["gateway.call", *stages]),
        ("finished", [*reversed(stages), "gateway.call"]),
    ]:
        for stage in order:
            records.append(
                dict(
                    stage=stage,
                    event=event,
                    record_ref=str(len(records)),
                    severity="info",
                )
            )
    records[-1]["severity"] = "warning"
    return receipt, records


@pytest.mark.parametrize(
    "defect",
    [
        "truncated",
        "automatic_retry",
        "data",
        "unknown",
        "status",
        "duplicated",
        "missing",
        "unbalanced",
        "severity",
        "wrong_phase",
    ],
)
def test_reject_mismatched_trace(defect):
    receipt, records = trace()
    assert len(verify_trace(receipt, records, "partial")) == 8
    if defect in ("truncated", "automatic_retry", "data"):
        receipt[defect] = True
    elif defect == "unknown":
        receipt["state"] = "unknown"
    elif defect == "status":
        receipt["observed_status"] = "ok"
    elif defect == "duplicated":
        records[2]["record_ref"] = records[1]["record_ref"]
    elif defect == "missing":
        records.pop()
    elif defect == "unbalanced":
        records[4], records[5] = records[5], records[4]
    elif defect == "severity":
        records[-1]["severity"] = "info"
    else:
        receipt["phases"][1]["stage"] = "cache.lookup"
    with pytest.raises(AssertionError):
        verify_trace(receipt, records, "partial")


@pytest.mark.parametrize(
    "field", ["window", "source", "count", "above_count", "above_days"]
)
def test_reject_wrong_segment_business_packet(field):
    stats = dict(count=1, above_count=1, above_days=1)
    query = dict(start_time=EDGES[0], end_time=EDGES[1])
    origin = dict(source_id="a")
    entry = dict(query=query, result=dict(provenance=origin, data=dict(summary=stats)))
    response = dict(structuredContent=dict(status="partial", data=[entry]))
    assert verify_business(response, 0) == "partial"
    if field == "window":
        query["end_time"] = EDGES[2]
    elif field == "source":
        origin["source_id"] = "b"
    else:
        stats[field] = 2
    with pytest.raises(AssertionError):
        verify_business(response, 0)
