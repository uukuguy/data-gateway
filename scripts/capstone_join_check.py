"""Validate paired join probes from one authorized session. Never issue a query."""

import re

from scripts.capstone_aggregate_check import complete_rows
from scripts.capstone_metadata import EvidenceRevision
from scripts.check_capstone_catalog import fingerprint


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _plan(request, plan):
    _require(
        plan.get("query_executed") is False
        and plan.get("execution_allowed") is True
        and plan.get("request_sha256") == fingerprint(request)
        and re.fullmatch("[0-9a-f]{64}", plan.get("query_ref") or ""),
        "invalid_preflight",
    )


def join_probes(request, plan):
    """Reconstruct counts independently. Caller reviews omitted filters and cost."""
    _plan(request, plan)
    tables = plan["tables"]
    review = plan["join_review"]
    hint = review["base_count_check"]
    key = tables[0]["primary_key"]
    _require(
        request.get("joins")
        and not review["is_key_check"]
        and [t["alias"] for t in tables]
        == ["t", *(j["alias"] for j in request["joins"])]
        and key
        and len(key) <= 40
        and hint["table"] == tables[0]["table_ref"]
        and all(
            re.fullmatch("[0-9a-f]{64}", t.get("schema_sha256") or "") for t in tables
        ),
        "missing_base_key_or_schema",
    )
    filters = request.get("filters", [])
    keep = [i for i, f in enumerate(filters) if f["field"].startswith("t.")]
    _require(
        hint["keep_filter_indexes"] == keep
        and hint["omit_filter_indexes"]
        == [i for i in range(len(filters)) if i not in keep],
        "filter_scope_changed",
    )
    base = dict(
        table=hint["table"], columns=[], filters=[filters[i] for i in keep], limit=1
    )
    joined = dict(request, columns=[], group_by=[], aggregates=[], limit=1)
    if len(key) == 1:
        base["aggregates"] = [{"op": "count", "field": "*", "as": "base_rows"}]
        joined["aggregates"] = [{"op": "count", "field": "*", "as": "joined_rows"}]
        for table in tables:
            pk, alias = table["primary_key"], table["alias"]
            if not pk or len(pk) != 1:
                continue
            field = f"{alias}.{pk[0]}"
            for op, suffix in (("count", "nonnull"), ("count_distinct", "distinct")):
                joined["aggregates"].append(
                    {"op": op, "field": field, "as": f"{alias}_{suffix}"}
                )
                if alias == "t":
                    base["aggregates"].append(
                        {"op": op, "field": field, "as": f"base_{suffix}"}
                    )
        projection = review["key_check_projection"]
        scope = "single_base_key"
    else:
        base["base_key_check"] = ["t." + name for name in key]
        joined["join_key_check"] = list(base["base_key_check"])
        projection = review["composite_key_projections"]["t"]
        scope = "composite_base_key"
    _require(
        hint["scope"] == scope
        and hint["request_sha256"] == fingerprint(base)
        and hint["projection"]
        == {k: v for k, v in base.items() if k not in ("filters", "table")}
        and fingerprint(dict(request, **projection)) == fingerprint(joined),
        "key_projection_changed",
    )
    return base, joined


def validate_join_plans(request, plan, before, after):
    """Run after both preflights, before reading either count."""
    revision = EvidenceRevision()
    revision.observe(plan)
    base, joined = join_probes(request, plan)
    for probe, checked, tables in (
        (base, before, plan["tables"][:1]),
        (joined, after, plan["tables"]),
    ):
        revision.observe(checked)
        _plan(probe, checked)
        _require(
            checked["tables"] == tables and checked["limit"] == 1,
            "table_binding_changed",
        )
    _require(after["join_review"]["is_key_check"] is True, "not_a_key_check")


def _counts(result, plan, names):
    rows = complete_rows(result, plan)
    _require(rows and len(rows) == 1, "incomplete_count")
    values = []
    for name in names:
        value = rows[0].get(name)
        if isinstance(value, str) and re.fullmatch("[0-9]{1,38}", value):
            value = int(value)
        _require(type(value) is int and value >= 0, "invalid_count")
        values.append(value)
    total, present, distinct = values
    _require(
        distinct <= present <= total and bool(present) == bool(distinct),
        "inconsistent_count",
    )
    return total, present, distinct


def compare_join_counts(request, plan, before, after, baseline, result):
    validate_join_plans(request, plan, before, after)
    total, present, unique = _counts(
        baseline, before, ("base_rows", "base_nonnull", "base_distinct")
    )
    rows, nonnull, retained = _counts(
        result, after, ("joined_rows", "t_nonnull", "t_distinct")
    )
    _require(
        retained <= unique
        and (present < total or rows == nonnull)
        and (total or not rows)
        and (present or not nonnull),
        "inconsistent_join_counts",
    )
    # A chain of left joins without predicates on joined tables preserves every
    # base row, even when a key is null. Contradictory evidence must be discarded.
    if (
        all(j["kind"] == "left" for j in request["joins"])
        and not plan["join_review"]["base_count_check"]["omit_filter_indexes"]
    ):
        _require(
            retained == unique
            and nonnull >= present
            and rows - nonnull >= total - present,
            "left_join_lost_base_rows",
        )
    return dict(
        missing_nonnull_keys=unique - retained,
        missing_base_rows=total - retained if total == unique else None,
        base_null_key_rows=total - present,
        joined_null_key_rows=rows - nonnull,
        repeated_joined_key_rows=nonnull - retained,
        business_semantics_verified=False,
        transaction_snapshot_verified=False,
    )
