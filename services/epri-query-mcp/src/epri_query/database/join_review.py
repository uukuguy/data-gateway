"""Describe join risks without touching records or changing the requested query."""


def join_review(request, tables, types):
    keys = {item["alias"]: item["primary_key"] for item in tables}

    def endpoint(ref):
        alias, name = ref.split(".", 1)
        key = keys[alias]
        if not key:
            match = "unknown"
        elif name not in key:
            match = "none"
        else:
            match = "full" if len(key) == 1 else "partial"
        return {
            "field": ref,
            "data_type": types[alias][name],
            "primary_key_match": match,
        }

    edges = []
    for join in request["joins"]:
        left, right = endpoint(join["left"]), endpoint(join["right"])
        edges.append(
            {
                "kind": join["kind"],
                "left": left,
                "right": right,
                "declared_types_differ": left["data_type"] != right["data_type"],
                "right_filter_indexes": [
                    i
                    for i, item in enumerate(request.get("filters", []))
                    if item["field"].partition(".")[0] == join["alias"]
                ],
            }
        )

    # A projection only. Never echo filter values or silently run another statement.
    counts = [{"op": "count", "field": "*", "as": "joined_rows"}]
    fields = {}
    for alias, key in keys.items():
        if not key or len(key) != 1 or key[0] not in types[alias]:
            continue
        fields[alias] = f"{alias}.{key[0]}"
        for op, suffix in (("count", "nonnull"), ("count_distinct", "distinct")):
            counts.append({"op": op, "field": fields[alias], "as": f"{alias}_{suffix}"})

    aggregates = request.get("aggregates", [])
    checking = bool(fields) and not request.get("group_by") and aggregates == counts
    return {
        "edges": edges,
        "cardinality_verified": False,
        "duplicate_sensitive_outputs": [
            a["as"] for a in aggregates if a["op"] in ("count", "sum", "avg")
        ],
        "single_key_fields": fields,
        "unchecked_aliases": [alias for alias in keys if alias not in fields],
        "is_key_check": checking,
        "key_check_projection": (
            {"columns": [], "group_by": [], "aggregates": counts, "limit": 1}
            if fields and not checking
            else None
        ),
        "guidance": [
            "A primary key declaration alone does not establish join multiplicity. Inner joins and right-side filters can remove rows.",
            "For an optional separate check replace only these projection fields, retain joins and filters, then preflight again. DISTINCT may scan the full input.",
            "Compare nonnull and distinct key counts across the filtered join before grouping. Repetition does not identify the responsible edge or justify deduplication.",
        ],
    }


def observe_keys(review, rows, truncated):
    """Only interpret a complete scalar count returned by an explicit check."""
    if not review["is_key_check"] or truncated or len(rows) != 1:
        return

    def count(key):
        value = rows[0].get(key)
        if (
            isinstance(value, str)
            and value.isascii()
            and value.isdigit()
            and len(value) <= 38
        ):
            value = int(value)
        return value if type(value) is int and value >= 0 else None

    total = count("joined_rows")
    observations = {}
    for alias in review["single_key_fields"]:
        present, distinct = count(f"{alias}_nonnull"), count(f"{alias}_distinct")
        if None in (total, present, distinct) or not 0 <= distinct <= present <= total:
            return
        if present and not distinct:
            return
        observations[alias] = {
            "null_key_rows": total - present,
            "repeated_nonnull_rows": present - distinct,
        }
    review["observed_key_counts"] = observations
