"""Paired count evidence must stay bound to the original preflight."""

from pathlib import Path
import sqlite3

import pytest

from scripts.capstone_join_check import (
    compare_join_counts,
    join_probes,
    validate_join_plans,
)


@pytest.fixture
def evidence(tmp_path, monkeypatch, request):
    root = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(root / "services/epri-query-mcp/src"))
    from epri_query.service import QueryService

    path = tmp_path / "keys.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE x(k INTEGER PRIMARY KEY, g TEXT);
            INSERT INTO x VALUES (1,'a'),(2,'a'),(3,NULL);
        """)
    engine = QueryService(
        dict(
            driver="sqlite",
            data_path=str(path),
            source_id="fixture",
            schemas=["main"],
            allowed_tables=["main.x"],
        )
    ).exploration
    preserve = getattr(request, "param", False)
    request = dict(
        table="main.x",
        joins=[dict(table="main.x", alias="p", left="t.g", right="p.g", kind="left")],
        filters=[
            dict(field="p.k", op="gt", value=0),
            dict(field="t.k", op="gte", value=1),
        ],
    )
    if preserve:
        request["filters"].pop(0)
    plan = engine.prepare(request)
    base, joined = join_probes(request, plan)
    assert base["filters"] == request["filters"][-1:]
    assert joined["filters"] == request["filters"]
    before, after = engine.prepare(base), engine.prepare(joined)
    validate_join_plans(request, plan, before, after)
    return (
        request,
        plan,
        before,
        after,
        engine.query(base, before["query_ref"]),
        engine.query(joined, after["query_ref"]),
    )


def test_detect_loss_despite_increased_total(evidence):
    proof = compare_join_counts(*evidence)
    assert proof["missing_base_rows"] == proof["missing_nonnull_keys"] == 1
    assert proof["repeated_joined_key_rows"] == 2
    assert (
        not proof["transaction_snapshot_verified"]
        and not proof["business_semantics_verified"]
    )


@pytest.mark.parametrize(
    "change",
    [
        "revision",
        "no_revision",
        "schema",
        "filter",
        "omit",
        "join",
        "projection",
        "digest",
    ],
)
def test_reject_mixed_plans_before_reads(evidence, change):
    request, plan, before, after = evidence[:4]
    if change == "revision":
        before["source_revision"] = "sqlite-v1:" + "a" * 64
    elif change == "no_revision":
        after.pop("source_revision")
    elif change == "schema":
        after["tables"][1]["schema_sha256"] = "b" * 64
    elif change == "filter":
        request["filters"][1]["value"] = 42
    elif change == "omit":
        plan["join_review"]["base_count_check"]["keep_filter_indexes"] = []
    elif change == "join":
        request["joins"][0]["kind"] = "inner"
    elif change == "projection":
        plan["join_review"]["key_check_projection"]["aggregates"][1]["field"] = "p.k"
    else:
        before["request_sha256"] = after["request_sha256"]
    with pytest.raises(ValueError):
        validate_join_plans(*evidence[:4])


@pytest.mark.parametrize(
    "change",
    [
        "ref",
        "truncated",
        "partial",
        "negative",
        "boolean",
        "float",
        "excess",
        "null",
        "missing",
    ],
)
def test_reject_inconsistent_results(evidence, change):
    baseline, result = evidence[-2:]
    if change == "ref":
        result["query_ref"] = baseline["query_ref"]
    elif change == "truncated":
        result["truncated"] = True
    elif change == "partial":
        baseline["whole_result_returned"] = False
    elif change == "null":
        result["rows"][0]["t_nonnull"] = 3
    elif change == "missing":
        baseline["rows"][0].pop("base_nonnull")
    else:
        result["rows"][0]["t_distinct"] = {
            "negative": -1,
            "boolean": True,
            "float": 2.0,
            "excess": 4,
        }[change]
    with pytest.raises(ValueError):
        compare_join_counts(*evidence)


@pytest.mark.parametrize("evidence", [True], indirect=True)
def test_unfiltered_left_join_must_preserve_keys(evidence):
    assert compare_join_counts(*evidence)["missing_base_rows"] == 0
    evidence[-1]["rows"][0]["t_distinct"] = 2
    with pytest.raises(ValueError, match="left_join_lost_base_rows"):
        compare_join_counts(*evidence)
