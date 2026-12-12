import asyncio
import sqlite3
from contextlib import closing
from unittest.mock import AsyncMock

import pytest

from scripts.capstone_region_evidence import (
    compare_level,
    directory,
    execute,
    layers,
    query_request,
    reference_tree,
)


def test_recursive_reference_and_two_join_limit():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE grid(ID TEXT, NAME TEXT, PARENT_ID TEXT)")
        db.executemany(
            "INSERT INTO grid VALUES(?,?,?)",
            [
                ("root", "Root", None),
                ("a", "Same", "root"),
                ("b", "Same", "root"),
                ("c", "Child", "a"),
                ("d", "Grandchild", "c"),
                ("other", "Same", None),
            ],
        )
        tree = reference_tree(db, "grid", "root")
        assert [set(level) for level in layers(tree, "root")] == [
            {"a", "b"},
            {"c"},
            {"d"},
        ]
        db.execute("INSERT INTO grid VALUES('a','Extra','root')")
        with pytest.raises(ValueError, match="ambiguous"):
            reference_tree(db, "grid", "root")
    for extra in ({"root": ("Root", "c")}, {"x": ("X", "absent")}, {"x": ("X", "d")}):
        with pytest.raises(ValueError):
            layers({**tree, **extra}, "root")


@pytest.mark.parametrize("depth", [1, 2, 3])
def test_filtered_aggregate_follows_each_parent_once(depth):
    request = query_request("grid", "root", depth, True, 1000)
    alias = "t"
    assert len(request["joins"]) == depth - 1
    for join in request["joins"]:
        assert join["left"] == alias + ".PARENT_ID"
        alias = join["alias"]
        assert join["right"] == alias + ".ID"
    assert request["filters"] == [
        dict(field=alias + ".PARENT_ID", op="eq", value="root")
    ]
    assert request["group_by"] == ["t.PARENT_ID"]
    assert [a["op"] for a in request["aggregates"]] == ["count", "count_distinct"]


@pytest.mark.parametrize(
    "defect",
    [
        "duplicate",
        "wrong_parent",
        "wrong_id",
        "wrong_name",
        "distinct",
        "missing_group",
        "duplicate_group",
    ],
)
def test_equal_totals_cannot_hide_wrong_members(defect):
    expected = {"a": ("Same", "p"), "b": ("Same", "p")}
    rows = [{"t.ID": key, "t.NAME": "Same", "t.PARENT_ID": "p"} for key in expected]
    groups = [{"t.PARENT_ID": "p", "records": 2, "identities": 2}]
    assert compare_level(expected, rows, groups) == dict(members=2, parent_groups=1)
    if defect == "duplicate":
        rows.append(rows[0])
    elif defect == "wrong_parent":
        rows[1]["t.PARENT_ID"] = "different"
    elif defect == "wrong_id":
        rows[1]["t.ID"] = "c"
    elif defect == "wrong_name":
        rows[1]["t.NAME"] = "Other"
    elif defect == "distinct":
        groups[0]["identities"] = 1
    elif defect == "missing_group":
        groups.clear()
    else:
        groups.append(groups[0])
    with pytest.raises(ValueError):
        compare_level(expected, rows, groups)


@pytest.mark.parametrize(
    "defect",
    [
        None,
        "duplicate",
        "revision",
        "offset",
        "total",
        "foreign",
        "parent",
        "premature_end",
    ],
)
def test_paging_pins_first_revision_and_checks_all_members(defect):
    expected = {"root": ("Root", None), "child": ("Child", "root")}

    async def call(provider, tool, scope, limit, offset, expected_scope_ref=None):
        assert (provider, tool, scope, limit) == (
            "epri-catalog",
            "get_region_members",
            "华北",
            1,
        )
        assert expected_scope_ref == ("v1" if offset else None)
        key = "child" if offset and defect != "duplicate" else "root"
        name, parent = expected[key]
        item = dict(
            name=name,
            source_parent_id="wrong" if defect == "parent" else parent,
            object_ref=dict(
                source_instance="other" if defect == "foreign" else "copy",
                object_type="grid",
                object_id=key,
            ),
            source_evidence=dict(
                table="grid", key={"ID": key}, relationship_field="PARENT_ID"
            ),
        )
        return dict(
            scope_ref="v2" if offset and defect == "revision" else "v1",
            root_grid_ids=["root"],
            source_instance="copy",
            directory_membership_verified=True,
            definition={"statistical_basis": None},
            historical_membership_verified=False,
            measurement_coverage_verified=False,
            operating_status_verified=False,
            model_completeness_verified=False,
            total_members=3 if defect == "total" else 2,
            members=[item],
            next_offset=None
            if offset or defect == "premature_end"
            else (0 if defect == "offset" else 1),
        )

    def run():
        return asyncio.run(directory(call, "copy", "grid", "root", expected, limit=1))

    if defect:
        with pytest.raises(AssertionError):
            run()
    else:
        assert run() == 2


@pytest.mark.parametrize(
    "defect", ["truncated", "wrong_ref", "bad_count", "incomplete", "blocked"]
)
def test_partial_rows_never_reach_reconciliation(defect):
    plan = dict(
        query_ref="plan",
        query_executed=False,
        execution_allowed=defect != "blocked",
        scan_risk="bounded_or_indexed",
        limit=1,
    )
    result = dict(
        query_ref="changed" if defect == "wrong_ref" else "plan",
        query_executed=True,
        truncated=defect == "truncated",
        whole_result_returned=defect not in {"incomplete", "truncated"},
        returned_rows=0 if defect == "bad_count" else 1,
        rows=[{}],
    )
    call = AsyncMock(side_effect=[plan, result])
    with pytest.raises(AssertionError):
        asyncio.run(execute(call, {"limit": 1}))
    assert call.await_count == (1 if defect == "blocked" else 2)
    if defect == "truncated":
        assert (
            asyncio.run(
                execute(
                    AsyncMock(side_effect=[plan, result]), {"limit": 1}, truncated=True
                )
            )
            is None
        )
