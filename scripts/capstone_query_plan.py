"""Verify a plan against the reviewed request and table definitions, without executing it."""

import re

from scripts.check_capstone_catalog import fingerprint


def check_plan(schema, request, plan, *, target=None):
    """Do not export or execute a mismatched, stale or ambiguous plan."""
    if (
        not isinstance(plan, dict)
        or not isinstance(plan.get("execution_plan"), dict)
        or plan.get("query_executed") is not False
        or plan.get("execution_plan", {}).get("data_query_executed") is not False
        or plan.get("business_semantics_verified") is not False
        or plan.get("request_sha256") != fingerprint(request)
        or plan.get("field_context_sha256")
        != request.get("expected_field_context_sha256")
        or schema.get("field_context_sha256")
        != request.get("expected_field_context_sha256")
        or plan.get("outputs")
        != (
            request["columns"]
            if "columns" in request
            else [a["as"] for a in request["aggregates"]]
        )
        or type(plan.get("limit")) is not int
        or plan.get("limit") != request["limit"]
        or type(plan.get("execution_allowed")) is not bool
        or plan.get("scan_risk") not in ("unknown", "high", "bounded_or_indexed")
        or not isinstance(plan.get("query_ref"), str)
        or not re.fullmatch("[0-9a-f]{64}", plan["query_ref"])
    ):
        return "preflight_evidence_mismatch"
    tables = plan.get("tables")
    expected = [("t", schema)]
    if target is not None:
        expected.append(("r", target))
    if (
        not isinstance(tables, list)
        or len(tables) != len(expected)
        or not all(isinstance(t, dict) for t in tables)
    ):
        return "preflight_evidence_mismatch"
    for table, (alias, definition) in zip(tables, expected):
        if (
            table.get("alias") != alias
            or table.get("table_ref") != definition["table_ref"]
            or table.get("primary_key") != definition["primary_key"]
            or table.get("schema_sha256")
            != fingerprint([definition["columns"], definition["primary_key"]])
        ):
            return "preflight_schema_mismatch"
    if not plan["execution_allowed"]:
        return "execution_risk"
    return None
