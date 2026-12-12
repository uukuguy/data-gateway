"""Cross-check one pinned region against the directory, structured queries and SQLite."""

from collections import Counter, defaultdict


def reference_tree(db, table, root):
    # UNION on IDs terminates even if a corrupt hierarchy contains a cycle.
    rows = db.execute(
        f"WITH RECURSIVE tree(id) AS (SELECT ID FROM {table} WHERE ID=? "
        f"UNION SELECT g.ID FROM {table} g JOIN tree t ON g.PARENT_ID=t.id) "
        f"SELECT g.ID,g.NAME,g.PARENT_ID FROM {table} g JOIN tree t ON g.ID=t.id",
        (root,),
    ).fetchall()
    result = {key: (name, parent) for key, name, parent in rows}
    if not result or len(rows) != len(result) or root not in result:
        raise ValueError("ambiguous source hierarchy")
    return result


def layers(tree, root):
    children = defaultdict(list)
    for key, (_, parent) in tree.items():
        children[parent].append(key)
    seen = {root}
    current = [root]
    result = []
    while current:
        current = [key for parent in current for key in children[parent]]
        if not current:
            break
        if seen.intersection(current) or len(result) >= 3:
            raise ValueError("cycle or hierarchy exceeds two-join contract")
        seen.update(current)
        result.append({key: tree[key] for key in current})
    if seen != set(tree):
        raise ValueError("disconnected hierarchy")
    return result


async def directory(call, source, table, root, expected, limit=100):
    members = {}
    revision = None
    pages = 0
    while len(members) < len(expected):
        offset = len(members)
        args = dict(scope="华北", offset=offset, limit=limit)
        if revision:
            args["expected_scope_ref"] = revision
        page = await call("epri-catalog", "get_region_members", **args)
        if revision is None:
            revision = page["scope_ref"]
            assert revision
        assert page["scope_ref"] == revision and page["root_grid_ids"] == [root]
        assert page["source_instance"] == source
        assert page["directory_membership_verified"] is True
        assert page["definition"]["statistical_basis"] is None
        assert all(
            page[key] is False
            for key in (
                "historical_membership_verified",
                "measurement_coverage_verified",
                "operating_status_verified",
                "model_completeness_verified",
            )
        )
        assert page["total_members"] == len(expected)
        assert len(page["members"]) == min(limit, len(expected) - offset)
        for item in page["members"]:
            ref = item["object_ref"]
            key = ref["object_id"]
            assert ref == dict(
                source_instance=source, object_type="grid", object_id=key
            )
            assert key not in members and key in expected
            evidence = item["source_evidence"]
            assert evidence["table"] == table and evidence["key"] == {"ID": key}
            assert evidence["relationship_field"] == "PARENT_ID"
            members[key] = (item["name"], item["source_parent_id"])
        assert page["next_offset"] == (
            len(members) if len(members) < len(expected) else None
        )
        pages += 1
    assert members == expected
    return pages


def query_request(table, root, depth, grouped, limit):
    if not 1 <= depth <= 3:
        raise ValueError("unsupported hierarchy depth")
    joins = []
    alias = "t"
    for target in ("p", "gp")[: depth - 1]:
        joins.append(
            dict(
                table=table,
                alias=target,
                left=alias + ".PARENT_ID",
                right=target + ".ID",
                kind="inner",
            )
        )
        alias = target
    request = dict(
        table=table,
        joins=joins,
        filters=[dict(field=alias + ".PARENT_ID", op="eq", value=root)],
        limit=limit,
    )
    if grouped:
        request.update(
            group_by=["t.PARENT_ID"],
            aggregates=[
                {"op": "count", "field": "*", "as": "records"},
                {"op": "count_distinct", "field": "t.ID", "as": "identities"},
            ],
        )
    else:
        request["columns"] = ["t.ID", "t.NAME", "t.PARENT_ID"]
    return request


async def execute(call, request, *, truncated=False, require_index=False):
    plan = await call("epri-query", "prepare_data_query", request=request)
    assert plan["query_executed"] is False and plan["execution_allowed"] is True
    assert plan["query_ref"] and plan["scan_risk"] != "high"
    assert plan["limit"] == request["limit"]
    if require_index:
        evidence = plan.get("execution_plan") or {}
        if (
            evidence.get("kind") != "sqlite_explain_query_plan"
            or evidence.get("uses_index") is not True
            or evidence.get("full_scan") is not False
            or evidence.get("scan_aliases") != []
        ):
            raise ValueError("indexed plan without full scan required")
    result = await call(
        "epri-query",
        "execute_data_query",
        request=request,
        expected_query_ref=plan["query_ref"],
    )
    assert result["query_ref"] == plan["query_ref"] and result["query_executed"] is True
    assert (
        result["truncated"] is truncated
        and result["whole_result_returned"] is not truncated
    )
    assert result["returned_rows"] == len(result["rows"]) <= request["limit"]
    if truncated:
        assert result["returned_rows"] == request["limit"]
        return None
    return result["rows"]


def compare_level(expected, rows, groups):
    actual = {r["t.ID"]: (r["t.NAME"], r["t.PARENT_ID"]) for r in rows}
    if len(actual) != len(rows) or actual != expected:
        raise ValueError("member or parent mismatch")
    counts = Counter(parent for _, parent in expected.values())
    totals = {r["t.PARENT_ID"]: (r["records"], r["identities"]) for r in groups}
    if len(totals) != len(groups) or totals != {k: (v, v) for k, v in counts.items()}:
        raise ValueError("group counts or distinct identities differ")
    return dict(members=len(actual), parent_groups=len(totals))


async def check_region(call, source, table, db, physical):
    definition = await call("epri-catalog", "resolve_region_scope", scope="华北")
    assert definition["scope_id"] == "north" and definition["statistical_basis"] is None
    (region,) = definition["members"]
    root = region["source_grid_id"]
    tree = reference_tree(db, physical, root)
    assert tree[root][0] == "华北电网"
    levels = layers(tree, root)
    assert len(levels) == 3
    pages = await directory(call, source, table, root, tree)
    assert pages > 1
    schema = await call("epri-query", "describe_data_table", table=table)
    assert schema["table_ref"] == table
    assert {"ID", "NAME", "PARENT_ID"} <= {c["name"] for c in schema["columns"]}
    await call(
        "epri-catalog",
        "get_region_members",
        scope="华北",
        limit=100,
        offset=100,
        expected_scope_ref="stale-fixture",
        reject="region_scope_changed",
    )
    # Discard the deliberately short result. Increasing the limit needs a new plan.
    short = query_request(table, root, 2, True, 2)
    assert await execute(call, short, truncated=True) is None
    summary = []
    for depth, expected in enumerate(levels, 1):
        rows = await execute(call, query_request(table, root, depth, False, 1000))
        groups = await execute(call, query_request(table, root, depth, True, 1000))
        summary.append(compare_level(expected, rows, groups))
    return dict(
        directory_pages=pages,
        total_including_root=len(tree),
        levels=summary,
        truncated_groups_discarded=True,
        stale_scope_rejected=True,
        historical_membership_verified=False,
        measurement_coverage_verified=False,
    )
