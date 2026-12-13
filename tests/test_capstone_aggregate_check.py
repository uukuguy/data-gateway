import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from scripts.capstone_aggregate_check import reconcile, verify_aggregate
from scripts.check_capstone_schema import discover, receipt


def request(op):
    return dict(
        table="private.table",
        limit=1,
        aggregates=[dict(op=op, field="t.v")],
        filters=[dict(field="t.ts", op="range", value=["2024-01-01", "2024-02-01"])],
    )


def details(values):
    return [{"t.v": v, "t.ts": "2024-01-01"} for v in values]


@pytest.mark.parametrize(
    "op,values,metric,state",
    [
        ("sum", [], None, "empty"),
        ("avg", [None, None], None, "all_null"),
        ("min", [None, 0, 4], 0, "zero"),
        ("max", [-1, 0, 4], 4, "nonzero"),
        ("sum", [-1, None, 1], 0, "zero"),
        ("avg", [1, 2, None], 1.5, "nonzero"),
    ],
)
def test_recompute(op, values, metric, state):
    status, proof = reconcile(
        request(op),
        details(values),
        dict(
            records=len(values),
            observed=sum(v is not None for v in values),
            metric=metric,
        ),
    )
    assert status == "ok" and proof["result_state"] == state
    assert not proof["independent_source_verified"] and "metric" not in proof


@pytest.mark.parametrize(
    "values,result,reason",
    [
        ([None], 0, "aggregate_value_mismatch"),
        ([1, 2], 0, "aggregate_value_mismatch"),
        ([True], 1, "invalid_numeric_or_time_evidence"),
        (["1"], 1, "invalid_numeric_or_time_evidence"),
        ([float("nan")], 1, "invalid_numeric_or_time_evidence"),
        ([0.1, 0.2], 0.30000000000000004, "aggregate_value_mismatch"),
    ],
)
def test_never_coerce_or_round_evidence(values, result, reason):
    assert reconcile(
        request("sum"),
        details(values),
        dict(
            records=len(values),
            observed=sum(v is not None for v in values),
            metric=result,
        ),
    ) == (reason, None)


def test_counts_and_exclusive_end():
    row = details([1])[0]
    summary = dict(records=1, observed=0, metric=1)
    assert reconcile(request("sum"), [row], summary) == (
        "aggregate_count_mismatch",
        None,
    )
    row["t.ts"] = "2024-02-01"
    assert reconcile(request("sum"), [row], dict(summary, observed=1)) == (
        "detail_outside_window",
        None,
    )


@pytest.mark.parametrize(
    "expected,driver,window",
    [
        ("live_production", "sqlite", ["2024-01-01", "2024-01-02"]),
        ("historical_copy", "sqlite", ["2024-01-01", "2024-01-02"]),
        ("synthetic", "dameng", ["2024-01-01", "2024-01-02"]),
        ("synthetic", "sqlite", None),
    ],
)
def test_explicit_verification_excludes_other_sources(expected, driver, window):
    client = AsyncMock()
    with pytest.raises(ValueError, match="synthetic SQLite"):
        asyncio.run(
            discover(
                client,
                None,
                expected,
                "s",
                "p",
                driver,
                "x",
                numeric_field="v",
                time_field="ts",
                preflight="sum",
                window=window,
                verify_synthetic=True,
            )
        )
    client.prepare.assert_not_called()


@pytest.mark.parametrize(
    "fault,reason,calls",
    [
        ("high", "execution_risk", 0),
        ("revoked", "access_view_mismatch", 1),
        ("truncated", "incomplete_execution_evidence", 1),
        ("wrong_ref", "incomplete_execution_evidence", 1),
        ("changed", "source_revision_invalid", 2),
        ("revoke_after", "access_view_mismatch", 2),
    ],
)
def test_no_partial_proof_or_retry(fault, reason, calls):
    common = dict(
        execution_allowed=True, tables=[], source_revision="v", scan_risk="unknown"
    )
    aggregate = dict(
        common,
        query_ref="agg",
        request_sha256="a",
        outputs=["metric", "records", "observed"],
        limit=1,
    )
    raw = dict(
        common, query_ref="raw", request_sha256="r", outputs=["t.v", "t.ts"], limit=1000
    )
    if fault == "high":
        raw["scan_risk"] = "high"
    executions = []

    async def read(key, **args):
        if key == "prepare":
            return "ok", raw
        assert key == "execute"
        ref = args["expected_query_ref"]
        executions.append(ref)
        if ref == "agg" and fault == "changed":
            return "source_revision_invalid", None
        result = dict(
            raw if ref == "raw" else aggregate,
            query_executed=True,
            whole_result_returned=True,
            truncated=fault == "truncated",
            returned_rows=1,
            business_semantics_verified=False,
            rows=(
                details([1])
                if ref == "raw"
                else [dict(metric=1, records=1, observed=1)]
            ),
        )
        if fault == "wrong_ref":
            result["query_ref"] = "old"
        return "ok", result

    async def view():
        if (fault == "revoked" and len(executions) == 1) or (
            fault == "revoke_after" and len(executions) == 2
        ):
            return "access_view_mismatch"

    outcome = asyncio.run(
        verify_aggregate(
            read,
            "prepare",
            "execute",
            {},
            request("sum"),
            aggregate,
            lambda *_: None,
            view,
        )
    )
    assert outcome == (reason, None)
    assert executions == ["raw", "agg"][:calls]
    report = receipt(*outcome, verify_synthetic=True)
    assert not report["same_source_recomputed"] and "query_executed" not in report


def reference():
    return dict(
        source_sha256="source",
        service_sha256="service",
        source_revision="revision",
        table="private.table",
        numeric_field="v",
        time_field="ts",
        op="sum",
        window=["2024-01-01", "2024-02-01"],
        rows=[["2024-01-01", 1], ["2024-01-01", 1], ["2024-01-01", None]],
    )


def bind(ref):
    from scripts.capstone_aggregate_check import reference_rows

    return reference_rows(
        ref, "source", "service", request("sum"), dict(source_revision="revision")
    )


@pytest.mark.parametrize(
    "field",
    [
        "source_sha256",
        "service_sha256",
        "source_revision",
        "table",
        "numeric_field",
        "time_field",
        "op",
        "window",
    ],
)
def test_reference_cannot_be_reused_across_scopes(field):
    assert bind(dict(reference(), **{field: "other"})) == (
        "reference_scope_mismatch",
        None,
    )


@pytest.mark.parametrize(
    "rows",
    [
        [["2024-02-01", 0]],
        [["2024-01-01", True]],
        [["bad", 1]],
        [["2024-01-01", float("inf")]],
        [[None, 0]],
        [["2024-01-01", 1]] * 1001,
        [],
    ],
)
def test_reference_format_and_empty_set(rows):
    status, counts = bind(dict(reference(), rows=rows))
    if not rows:
        assert status == "ok" and counts == {}
    else:
        assert status == "invalid_reference" and counts is None


def test_reference_preserves_duplicates_nulls_and_timestamps_without_ordering():
    from scripts.capstone_aggregate_check import detail_request, matches_reference

    raw = detail_request(request("sum"))
    status, counts = bind(reference())
    assert status == "ok"
    assert matches_reference(raw, details([None, 1.0, 1]), counts)
    assert not matches_reference(raw, details([None, 1]), counts)
    assert not matches_reference(raw, details([0, 1, 1]), counts)
    changed = details([None, 1, 1])
    changed[-1]["t.ts"] = "2024-01-02"
    assert not matches_reference(raw, changed, counts)


@pytest.mark.parametrize(
    "literal,actual,matches",
    [
        ("1.00000000000000001", 1, False),
        ("1e-400", 0, False),
        ("9007199254740993.0", 9007199254740992, False),
        ("9007199254740993.0", 9007199254740993, True),
        ("0.10", 0.1, True),
        ("-0e-400", 0, True),
    ],
)
def test_private_json_reference_preserves_original_decimals(
    tmp_path, literal, actual, matches
):
    from scripts.capstone_field_errors import read_receipt
    from scripts.capstone_aggregate_check import detail_request, matches_reference

    path = tmp_path / "reference.json"
    template = dict(reference(), rows=[["2024-01-01", "literal"]])
    path.write_text(json.dumps(template).replace('"literal"', literal))
    status, expected = bind(read_receipt(path, exact_decimals=True))
    assert status == "ok"
    assert (
        matches_reference(detail_request(request("sum")), details([actual]), expected)
        is matches
    )


def test_reference_never_enables_execution():
    client = AsyncMock()
    with pytest.raises(ValueError, match="explicit synthetic"):
        asyncio.run(
            discover(
                client,
                None,
                "synthetic",
                "s",
                "p",
                "sqlite",
                "x",
                reference=reference(),
            )
        )
    client.prepare.assert_not_called()


def test_nanosecond_window_excludes_end_without_rounding_away_start():
    req = request("sum")
    start = "2024-01-01T00:00:00.123456781"
    end = "2024-01-01T00:00:00.123456782"
    req["filters"][0]["value"] = [start, end]
    summary = dict(records=1, observed=1, metric=1)
    row = {"t.ts": start, "t.v": 1}
    assert reconcile(req, [row], summary)[0] == "ok"
    row["t.ts"] = end
    assert reconcile(req, [row], summary)[0] == "detail_outside_window"


@pytest.mark.parametrize(
    "value",
    [
        "12:00",
        "2024-02-30",
        "2024-01-01T12:00:00Z",
        "2024-01-01T12:00:00.1234567891",
        "2024-01-01.1",
        "2024-01-01T12:00.01",
        None,
    ],
)
def test_invalid_source_local_time_is_not_truncated(value):
    from scripts.capstone_aggregate_check import local_time_key

    with pytest.raises(ValueError):
        local_time_key(value)
