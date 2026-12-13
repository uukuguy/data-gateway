"""Describe join risks without touching records or changing the requested query."""

from .aggregate_review import count_value


def composite_keys(tables, types):
    """Only whole, ordered, visible keys can be proposed or accepted."""
    return {
        item["alias"]: [f"{item['alias']}.{name}" for name in item["primary_key"]]
        for item in tables
        if 2 <= len(item["primary_key"] or []) <= 40
        and all(name in types[item["alias"]] for name in item["primary_key"])
    }


def key_counts_sql(fields, alias, quote, source, conditions, *, baseline=False):
    """Group by physical columns, never concatenate components or return key values."""
    names = ["joined_rows", alias + "_nonnull", alias + "_distinct"]
    if baseline:
        names = ["base_rows", "base_nonnull", "base_distinct"]
    missing = " OR ".join(f"{field} IS NULL" for field in fields)
    inner = f'COUNT(*) AS "n", CASE WHEN {missing} THEN 0 ELSE 1 END AS "present"'
    outer = [
        'COALESCE(SUM("n"),0)',
        'COALESCE(SUM(CASE WHEN "present"=1 THEN "n" ELSE 0 END),0)',
        'COALESCE(SUM("present"),0)',
    ]
    projection = ",".join(
        f"{expr} AS {quote(name)}" for expr, name in zip(outer, names)
    )
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    groups = f'SELECT {inner} FROM {source}{where} GROUP BY ' + ",".join(fields)
    return names, f'SELECT {projection} FROM ({groups}) "dg_key_groups"'


def base_count_check(request, table, key, composite, fingerprint):
    """Bind a separate baseline without returning predicates or scheduling a read."""
    filters = request.get("filters", [])
    keep, omit = [], []
    for index, item in enumerate(filters):
        (keep if item["field"].startswith("t.") else omit).append(index)
    counts = [{"op": "count", "field": "*", "as": "base_rows"}]
    if key:
        counts.extend([
            {"op": "count", "field": key, "as": "base_nonnull"},
            {"op": "count_distinct", "field": key, "as": "base_distinct"},
        ])
    projection = {"columns": [], "aggregates": counts, "limit": 1}
    scope = "single_base_key" if key else "row_count_only"
    if composite:
        scope = "composite_base_key"
        projection = {"columns": [], "base_key_check": composite, "limit": 1}
    baseline = dict(projection, table=table, filters=[filters[i] for i in keep])
    return {
        "scope": scope,
        "table": table,
        "projection": projection,
        "keep_filter_indexes": keep,
        "omit_filter_indexes": omit,
        "request_sha256": fingerprint(baseline),
        "guidance": [
            "Optional separate preflight. Review omitted predicates and scan cost first. Build a fresh request from projection, table and filters at keep_filter_indexes (use [] when empty). Verify request_sha256 and base schema before execution.",
            "Compare only complete counts on the same source version. Equal row totals can hide both lost and repeated keys. A difference can be intentional after filtering.",
            "Compare base_distinct with t_distinct from the matching joined key check. Check base_rows = base_nonnull = base_distinct before interpreting lost keys as lost rows."
            if key or composite else "Row counts alone cannot establish key coverage.",
        ],
    }


def join_review(request, tables, types, fingerprint):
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

    def key_coverage(pairs, side):
        alias = pairs[0][side]["field"].split(".", 1)[0]
        key = keys[alias]
        if not key or not all(name in types[alias] for name in key):
            return {"match": "unknown", "missing_fields": None}
        used = {pair[side]["field"] for pair in pairs}
        missing = [f"{alias}.{name}" for name in key if f"{alias}.{name}" not in used]
        match = "full" if not missing else "none" if len(missing) == len(key) else "partial"
        return {"match": match, "missing_fields": missing}

    edges = []
    for join in request["joins"]:
        pairs = []
        for pair in [join, *join.get("additional_pairs", [])]:
            left, right = endpoint(pair["left"]), endpoint(pair["right"])
            pairs.append({
                "left": left, "right": right,
                "declared_types_differ": left["data_type"] != right["data_type"],
            })
        edges.append(
            {
                "kind": join["kind"],
                "confirmed_foreign_key_direction": join.get("foreign_key_direction"),
                "left": pairs[0]["left"],
                "right": pairs[0]["right"],
                "additional_pairs": pairs[1:],
                "declared_types_differ": any(p["declared_types_differ"] for p in pairs),
                "key_coverage": {side: key_coverage(pairs, side) for side in ("left", "right")},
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
    composites = composite_keys(tables, types)
    active = next(
        (
            alias
            for alias, key in composites.items()
            if request.get("join_key_check") == key
        ),
        None,
    )
    checking = bool(fields) and not request.get("group_by") and aggregates == counts
    paired = request.get("join_coverage_check") is not None
    base_key = composites.get("t") or ([fields["t"]] if "t" in fields else None)
    covered = {"t"} if paired else {active} if active else set(fields)
    checking = checking or paired
    return {
        "edges": edges,
        "single_statement_counts": paired,
        "coverage_projection": {
            "columns": [], "group_by": [], "aggregates": [], "limit": 1,
            "join_coverage_check": base_key,
        } if base_key and not checking and not active else None,
        "base_count_check": base_count_check(
            request, tables[0]["table_ref"], fields.get("t"), composites.get("t"), fingerprint
        ),
        "cardinality_verified": False,
        "duplicate_sensitive_outputs": [
            a["as"] for a in aggregates if a["op"] in ("count", "sum", "avg")
        ],
        "single_key_fields": fields,
        "composite_key_projections": {
            alias: {
                "columns": [],
                "group_by": [],
                "aggregates": [],
                "limit": 1,
                "join_key_check": key,
            }
            for alias, key in composites.items()
            if not active and not checking
        },
        "composite_key_alias": active,
        "unchecked_aliases": [alias for alias in keys if alias not in covered],
        "is_key_check": checking or active is not None,
        "key_check_projection": (
            {"columns": [], "group_by": [], "aggregates": counts, "limit": 1}
            if fields and not checking and not active
            else None
        ),
        "guidance": [
            "For one statement use coverage_projection with the original joins and filters. Review base_count_check.omit_filter_indexes first. Only the base branch drops those predicates. Both branches may scan all matching rows. No snapshot guarantee.",
            "key_coverage evaluates all equality pairs together. Missing key fields are not suggested mappings. Verify any additional_pairs against relationship metadata.",
            "A primary key declaration alone does not establish join multiplicity. Inner joins and right-side filters can remove rows.",
            "For an optional separate check replace only these projection fields, retain joins and filters, then preflight again. DISTINCT and GROUP BY may scan the full input.",
            "Check one composite key at a time. Any missing component counts as a null key. Counts cover the filtered join before business grouping. Repetition does not identify the responsible edge or justify deduplication.",
        ],
    }


def observe_keys(review, rows, truncated):
    """Only interpret a complete scalar count returned by an explicit check."""
    if review.get("single_statement_counts"):
        review["count_status"] = "incomplete"
    if not review["is_key_check"] or truncated or len(rows) != 1:
        return

    def count(key):
        return count_value(rows[0].get(key))

    if review.get("single_statement_counts"):
        review["count_status"] = "inconsistent"
    total = count("joined_rows")
    observations = {}
    active = review.get("composite_key_alias")
    paired = review.get("single_statement_counts")
    aliases = ["t"] if paired else [active] if active else review["single_key_fields"]
    for alias in aliases:
        present, distinct = count(f"{alias}_nonnull"), count(f"{alias}_distinct")
        if None in (total, present, distinct) or not 0 <= distinct <= present <= total:
            return
        if present and not distinct:
            return
        observations[alias] = {
            "null_key_rows": total - present,
            "repeated_nonnull_rows": present - distinct,
        }
    if paired:
        base, complete, unique = (count(k) for k in ("base_rows", "base_nonnull", "base_distinct"))
        preserves = all(edge["kind"] == "left" and not edge["right_filter_indexes"] for edge in review["edges"])
        if (None in (base, complete, unique) or not distinct <= unique <= complete <= base
                or bool(complete) != bool(unique) or (complete == base and present != total)
                or (preserves and (distinct != unique or present < complete or total - present < base - complete))):
            return
        review["base_key_coverage"] = {
            "missing_nonnull_keys": unique - distinct,
            "missing_base_rows": base - distinct if base == unique else None,
            "base_null_key_rows": base - complete,
            "base_repeated_nonnull_rows": complete - unique,
            "transaction_snapshot_verified": False,
        }
        review["count_status"] = "compared"
    review["observed_key_counts"] = observations
