"""Compare a previously executed window aggregate with private reference rows offline."""

import argparse
from decimal import Decimal
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re

from scripts.capstone_field_errors import parse_receipt, read_receipt
from scripts.capstone_metadata import local_time_key
from scripts.check_capstone_catalog import fingerprint
from scripts.check_capstone_schema import aggregate_request
from scripts.check_capstone_sources import ENVIRONMENTS


def number(value):
    # The query driver serializes Decimal as a string to preserve precision.
    if isinstance(value, str) and re.fullmatch(
        r"-?(?:0|[1-9][0-9]*)(?:[.][0-9]+)?(?:[eE][+-]?[0-9]+)?", value
    ):
        value = Decimal(value)
    if type(value) not in (int, Decimal):
        raise ValueError
    value = Decimal(value)
    # Bound expansion before constructing a rational from exponential notation.
    if (
        not value.is_finite()
        or abs(value.as_tuple().exponent) > 4096
        or len(value.as_tuple().digits) > 4096
    ):
        raise ValueError
    return Fraction(value)


def recompute(rows, op, window):
    start, end = map(local_time_key, window)
    if start >= end or not isinstance(rows, list):
        raise ValueError
    values = []
    for pair in rows:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError
        stamp, value = pair
        if not start <= local_time_key(stamp) < end:
            raise ValueError
        if value is not None:
            values.append(number(value))
    if not values:
        return None
    if op == "avg":
        return sum(values) / len(values)
    return {"sum": sum, "min": min, "max": max}[op](values)


def same_source(binding, origin, result, ref):
    driver = binding["driver"]
    for key in ("source", "service"):
        name = origin[key + "_instance"]
        digest = key + "_sha256"
        if (
            not isinstance(name, str)
            or not name.strip()
            or not (fingerprint(name) == binding[digest] == ref[digest])
        ):
            return False
    if not (
        origin["driver"] == driver
        and origin["data_environment"]
        == binding["data_environment"]
        == ref["data_environment"]
        and ref["data_environment"] in ENVIRONMENTS
    ):
        return False
    if driver == "sqlite":
        revision = ref["source_revision"]
        return (
            binding["source_revision_bound"] is True
            and re.fullmatch(r"sqlite-v1:[0-9a-f]{64}", revision) is not None
            and revision == result["source_revision"]
            and fingerprint(revision) == binding["revision_sha256"]
        )
    return (
        driver == "dameng"
        and binding["source_revision_bound"] is False
        and "revision_sha256" not in binding
        and ref["source_revision"] is None
        and "source_revision" not in result
        and result["schema_rechecked"] is True
    )


def count_value(value):
    if (
        isinstance(value, str)
        and len(value) <= 38
        and value.isascii()
        and value.isdigit()
    ):
        value = int(value)
    if type(value) is not int or value < 0:
        raise ValueError
    return value


def check_counts(row, rows):
    """Compare independent row multiplicities. Equal counts cannot establish coverage."""
    if count_value(row["records"]) != len(rows):
        return "record_count_mismatch"
    if count_value(row["observed"]) != sum(value is not None for _, value in rows):
        return "nonnull_count_mismatch"
    if count_value(row["distinct_times"]) != len(
        {local_time_key(stamp) for stamp, _ in rows}
    ):
        return "distinct_time_count_mismatch"
    return None


def valid_reference(ref):
    return (
        set(ref)
        == {
            "source_sha256",
            "service_sha256",
            "data_environment",
            "source_revision",
            "table",
            "numeric_field",
            "time_field",
            "window",
            "op",
            "rows",
        }
        and ref["op"] in ("sum", "avg", "min", "max")
        and isinstance(ref["window"], list)
    )


def compare(plan, packet, ref):
    if not (
        plan["scope"] == "authorized_aggregate_preflight_only"
        and plan["stop_reason"] is None
        and plan["query_executed"] is False
        and plan["matched_field_types"] == ["numeric", "time"]
        and plan["business_semantics_verified"] is False
        and plan["business_data_verified"] is False
        and plan["production_verified"] is False
    ):
        return "invalid_preflight"
    if not valid_reference(ref):
        return "invalid_reference"
    if packet["status"] != "ok" or packet.get("error") is not None:
        return "invalid_result"
    result = packet["data"]
    if not same_source(plan["evidence_binding"], packet["provenance"], result, ref):
        return "source_mismatch"
    with_counts = plan.get("window_counts_requested", False)
    if type(with_counts) is not bool:
        return "invalid_preflight"
    fields = dict(numeric=ref["numeric_field"], time=ref["time_field"])
    request = aggregate_request(
        dict(table_ref=ref["table"], field_bindings=fields),
        ref["op"],
        ref["window"],
        with_counts=with_counts,
    )
    outputs = [a["as"] for a in request["aggregates"]]
    if "field_terms_sha256" in plan or "field_context_sha256" in plan:
        context = plan.get("field_context_sha256")
        if not isinstance(context, str) or not re.fullmatch("[0-9a-f]{64}", context):
            return "plan_mismatch"
        request["expected_field_context_sha256"] = context
    if not (
        plan.get("field_context_sha256") == result.get("field_context_sha256")
        and fingerprint(fields) == plan["field_bindings_sha256"]
        and fingerprint(ref["table"]) == plan["table_sha256"]
        and fingerprint(request) == plan["request_sha256"] == result["request_sha256"]
        and re.fullmatch("[0-9a-f]{64}", result["query_ref"])
        and fingerprint(result["query_ref"]) == plan["plan_sha256"]
        and isinstance(result["tables"], list)
        and len(result["tables"]) == 1
        and result["tables"][0]["alias"] == "t"
        and result["tables"][0]["table_ref"] == ref["table"]
        and result["tables"][0]["schema_sha256"] == plan["schema_sha256"]
    ):
        return "plan_mismatch"
    if not (
        result["execution_allowed"] is True
        and result["query_executed"] is True
        and result["business_semantics_verified"] is False
        and result["truncated"] is False
        and result["whole_result_returned"] is True
        and all(
            type(result[k]) is int and result[k] == 1
            for k in ("limit", "returned_rows")
        )
        and result["outputs"] == outputs
        and isinstance(result["rows"], list)
        and len(result["rows"]) == 1
        and isinstance(result["rows"][0], dict)
        and set(result["rows"][0]) == set(outputs)
    ):
        return "invalid_result"
    value = result["rows"][0]["metric"]
    actual = None if value is None else number(value)
    expected = recompute(ref["rows"], ref["op"], ref["window"])
    if actual != expected:
        return "aggregate_mismatch"
    if with_counts:
        return check_counts(result["rows"][0], ref["rows"])
    return None


def check_claim(claim, result_bytes, ref, row):
    """Check one structured answer against evidence already verified with counts."""
    context = ("table", "numeric_field", "time_field", "window", "op")
    if set(claim) != {*context, "result_sha256", "state", "metric"}:
        return "invalid_claim"
    if claim["result_sha256"] != hashlib.sha256(result_bytes).hexdigest():
        return "claim_citation_mismatch"
    if any(claim[key] != ref[key] for key in context):
        return "claim_context_mismatch"
    if not ref["rows"]:
        state = "no_rows"
    elif row["metric"] is None:
        state = "all_null"
    else:
        state = "value"
    if claim["state"] != state:
        return "claim_state_mismatch"
    value = claim["metric"]
    if value is None or row["metric"] is None:
        if value is not row["metric"]:
            return "claim_metric_mismatch"
    elif number(value) != number(row["metric"]):
        return "claim_metric_mismatch"
    return None


def main(argv):
    parser = argparse.ArgumentParser(
        prog="data-gateway-check.pyz compare", description=__doc__
    )
    for name in ("preflight", "result", "reference"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument(
        "--claim",
        type=Path,
        help="Check a structured answer citing the exact result file (requires --with-counts preflight).",
    )
    args = parser.parse_args(argv)
    matched = counted = False
    try:
        plan = read_receipt(args.preflight, exact_decimals=True)
        raw = args.result.read_bytes()
        packet = parse_receipt(raw, exact_decimals=True)
        ref = read_receipt(args.reference, exact_decimals=True)
        reason = compare(plan, packet, ref)
        matched = reason is None
        counted = matched and plan.get("window_counts_requested") is True
        if matched and args.claim is not None:
            if not counted:
                reason = "claim_requires_counts"
            else:
                claim = read_receipt(args.claim, exact_decimals=True)
                reason = check_claim(claim, raw, ref, packet["data"]["rows"][0])
    except (OSError, KeyError, ValueError, TypeError, ArithmeticError, RecursionError):
        reason = "invalid_claim" if matched else "invalid_input"
    report = dict(
        scope="offline_aggregate_comparison",
        stop_reason=reason,
        aggregate_matched=matched,
        window_counts_matched=counted,
        gateway_contacted=False,
        query_executed_by_checker=False,
        production_verified=False,
        independent_source_verified=False,
        coverage_verified=False,
        business_semantics_verified=False,
    )
    if args.claim is not None:
        report.update(
            structured_claim_matched=reason is None, business_answer_verified=False
        )
    print(json.dumps(report))
    if reason:
        raise SystemExit(2)
