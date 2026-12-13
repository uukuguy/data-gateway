"""Explain nullable aggregates using only counts in the requested projection."""

from collections import Counter


def count_value(value):
    # Some database drivers preserve exact decimal integers as strings.
    if (
        isinstance(value, str)
        and len(value) <= 38
        and value.isascii()
        and value.isdigit()
    ):
        value = int(value)
    return value if type(value) is int and value >= 0 else None


def aggregate_review(aggregates, groups):
    fields, counts = {}, {}
    for item in aggregates:
        field = item["field"]
        if item["op"] == "count":
            counts.setdefault(field, item["as"])
        elif item["op"] in ("sum", "avg", "min", "max"):
            fields.setdefault(field, []).append(item["as"])
    if not fields:
        return None

    missing = [field for field in ("*", *fields) if field not in counts]
    fits = len(groups) + len(aggregates) + len(missing) <= 40
    suggestions = []
    if fits:
        taken = {item["as"].casefold() for item in aggregates}
        aliases = (
            f"dg_count_{i}" for i in range(1, 41) if f"dg_count_{i}" not in taken
        )
        for field in missing:
            suggestions.append({"op": "count", "field": field, "as": next(aliases)})

    status = "ready"
    action = "Compare row and non-null counts in each result row."
    if missing:
        status = "append_counts" if fits else "output_limit"
        action = (
            "Add the entries in append_counts to request.aggregates and preflight again before execution."
            if fits
            else "Reduce projected outputs and preflight again to make room for row and non-null counts."
        )
    return {
        "grouped": bool(groups),
        "row_count_output": counts.get("*"),
        "fields": [
            {
                "field": field,
                "outputs": outputs,
                "nonnull_count_output": counts.get(field),
            }
            for field, outputs in fields.items()
        ],
        "count_status": status,
        "append_counts": suggestions,
        "coverage_verified": False,
        "guidance": (
            f"{action} "
            "Counts describe filtered rows after joins. Missing records outside the result, "
            "time coverage, units and additivity remain unverified. Never replace NULL with zero."
        ),
    }


def _input_state(row, total_key, field, grouped):
    if total_key is None or field["nonnull_count_output"] is None:
        return "unknown"
    total = count_value(row.get(total_key))
    present = count_value(row.get(field["nonnull_count_output"]))
    if total is None or present is None or present > total or (grouped and total == 0):
        return "inconsistent"
    if any(
        key not in row or (row[key] is None) != (present == 0)
        for key in field["outputs"]
    ):
        return "inconsistent"
    if total == 0:
        return "empty_input"
    if present == 0:
        return "all_null"
    return "some_null" if present < total else "no_null"


def observe_aggregates(review, rows, truncated):
    """Count result groups, never infer a state for omitted groups."""
    grouped = review["grouped"]
    if not grouped and (truncated or len(rows) != 1):
        review["scope"] = "invalid_scalar_result"
        return
    review["scope"] = "returned_groups_only" if truncated else "complete_result"
    for field in review["fields"]:
        states = Counter(
            _input_state(row, review["row_count_output"], field, grouped)
            for row in rows
        )
        field["result_rows_by_input_state"] = dict(states)
