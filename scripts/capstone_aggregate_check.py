"""Recompute a bounded synthetic aggregate from the same source's complete detail."""

from collections import Counter
from datetime import datetime
from fractions import Fraction
import math
import re

DETAIL_LIMIT = 1000
_LOCAL_TIME = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}(?:[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2})?)?)"
    r"(?:\.([0-9]{1,9}))?"
)


def local_time_key(value):
    """Compare ISO source-local bounds without rounding away fractional seconds."""
    match = _LOCAL_TIME.fullmatch(value) if isinstance(value, str) else None
    if not match or (match[2] and len(match[1]) != 19):
        raise ValueError("Expected a local ISO date or timestamp without an offset")
    return datetime.fromisoformat(match[1]), int((match[2] or "").ljust(9, "0"))


def detail_request(request):
    return dict(
        table=request["table"],
        filters=request["filters"],
        columns=[request["aggregates"][0]["field"], request["filters"][0]["field"]],
        limit=DETAIL_LIMIT,
    )


def complete_rows(result, plan):
    rows = result.get("rows")
    if (
        result.get("query_executed") is not True
        or result.get("whole_result_returned") is not True
        or result.get("truncated") is not False
        or result.get("business_semantics_verified") is not False
        or not isinstance(rows, list)
        or type(result.get("returned_rows")) is not int
        or result["returned_rows"] != len(rows)
        or len(rows) > plan["limit"]
        or any(
            result.get(key) != plan[key]
            for key in (
                "query_ref",
                "request_sha256",
                "tables",
                "outputs",
                "limit",
                "source_revision",
            )
        )
        or any(
            not isinstance(row, dict) or set(row) != set(plan["outputs"])
            for row in rows
        )
    ):
        return None
    return rows


def number(value):
    if type(value) is int or (type(value) is float and math.isfinite(value)):
        return Fraction(str(value))
    raise ValueError("Expected a finite JSON number")


def reference_rows(reference, source_digest, service_digest, request, plan):
    """Bind a private expected multiset to the selected task before execution."""
    aggregate = request["aggregates"][0]
    predicate = request["filters"][0]
    expected = dict(
        source_sha256=source_digest,
        service_sha256=service_digest,
        source_revision=plan["source_revision"],
        table=request["table"],
        numeric_field=aggregate["field"].removeprefix("t."),
        time_field=predicate["field"].removeprefix("t."),
        op=aggregate["op"],
        window=predicate["value"],
    )
    if not isinstance(reference, dict) or set(reference) != set(expected) | {"rows"}:
        return "invalid_reference", None
    if any(reference[key] != value for key, value in expected.items()):
        return "reference_scope_mismatch", None
    rows = reference["rows"]
    if not isinstance(rows, list) or len(rows) > DETAIL_LIMIT:
        return "invalid_reference", None
    start, end = map(local_time_key, expected["window"])
    counts = Counter()
    try:
        for pair in rows:
            if not isinstance(pair, list) or len(pair) != 2:
                return "invalid_reference", None
            stamp, value = pair
            if not start <= local_time_key(stamp) < end:
                return "invalid_reference", None
            counts[stamp, None if value is None else number(value)] += 1
    except (ValueError, TypeError, OverflowError):
        return "invalid_reference", None
    return "ok", counts


def matches_reference(detail, rows, expected):
    field, stamp = detail["columns"]
    try:
        return (
            Counter(
                (r[stamp], None if r[field] is None else number(r[field])) for r in rows
            )
            == expected
        )
    except (KeyError, ValueError, TypeError, OverflowError):
        return False


def reconcile(request, rows, summary):
    field = request["aggregates"][0]["field"]
    op = request["aggregates"][0]["op"]
    (predicate,) = request["filters"]
    start, end = map(local_time_key, predicate["value"])
    if (
        type(summary.get("records")) is not int
        or type(summary.get("observed")) is not int
        or summary["records"] != len(rows)
        or "metric" not in summary
    ):
        return "aggregate_count_mismatch", None
    values = []
    try:
        for row in rows:
            stamp = local_time_key(row[predicate["field"]])
            if not start <= stamp < end:
                return "detail_outside_window", None
            if row[field] is not None:
                values.append(number(row[field]))
        if len(values) != summary["observed"]:
            return "aggregate_count_mismatch", None
        if not values:
            if summary["metric"] is not None:
                return "aggregate_value_mismatch", None
            state = "all_null" if rows else "empty"
        else:
            expected = {
                "avg": lambda: sum(values) / len(values),
                "sum": lambda: sum(values),
                "min": lambda: min(values),
                "max": lambda: max(values),
            }[op]()
            observed = number(summary["metric"])
            if observed != expected:
                return "aggregate_value_mismatch", None
            state = "zero" if observed == 0 else "nonzero"
    except (KeyError, ValueError, TypeError, OverflowError):
        return "invalid_numeric_or_time_evidence", None
    return "ok", dict(
        records=len(rows),
        observed=len(values),
        result_state=state,
        same_source_recomputed=True,
        independent_source_verified=False,
    )


async def verify_aggregate(
    read,
    prepare,
    execute,
    schema,
    request,
    plan,
    check_plan,
    current_view,
    *,
    expected_rows=None,
):
    detail = detail_request(request)
    status, raw_plan = await read(prepare, request=detail)
    if raw_plan is None:
        return status, None
    if reason := check_plan(schema, detail, raw_plan):
        return reason, None
    if any(
        p.get("execution_allowed") is not True or p["scan_risk"] == "high"
        for p in (plan, raw_plan)
    ):
        return "execution_risk", None

    async def run(body, bound):
        if reason := await current_view():
            return reason, None
        status, result = await read(
            execute, request=body, expected_query_ref=bound["query_ref"]
        )
        if result is None:
            return status, None
        rows = complete_rows(result, bound)
        return (
            ("ok", rows)
            if rows is not None
            else ("incomplete_execution_evidence", None)
        )

    status, rows = await run(detail, raw_plan)
    if rows is None:
        return status, None
    if expected_rows is not None and not matches_reference(detail, rows, expected_rows):
        return "reference_rows_mismatch", None
    status, totals = await run(request, plan)
    if totals is None:
        return status, None
    if len(totals) != 1:
        return "incomplete_execution_evidence", None
    if reason := await current_view():
        return reason, None
    status, proof = reconcile(request, rows, totals[0])
    if proof is not None:
        proof["reference_rows_matched"] = expected_rows is not None
    return status, proof
