"""Check decimal and missingness controls for native minute aggregates."""

import asyncio
from datetime import datetime

import pytest

from scripts.capstone_bucket_evidence import ABSENT
from scripts.capstone_plant_columns import check_column, combine, verify_columns
from scripts.capstone_plant_daily import ZONE


def test_empty_column_and_zero_sum_are_distinct():
    samples = [ABSENT] * 60 + [None, 0] + [None] * 58
    row = dict(
        records=1,
        count_V00=0,
        avg_V00=None,
        sum_V00=None,
        count_V01=1,
        avg_V01=0,
        sum_V01=0,
    )
    assert check_column(row, "V00", samples) == (0, None, None)
    assert check_column(row, "V01", samples) == (1, 0, 0)
    row["sum_V00"] = 0
    with pytest.raises(AssertionError):
        check_column(row, "V00", samples)


@pytest.mark.parametrize(
    "fault",
    [
        dict(records=4),
        dict(count_V00=3),
        dict(sum_V00=0),
        dict(avg_V00=1),
        dict(count_V00=True),
    ],
)
def test_rejects_compensating_or_incorrect_aggregates(fault):
    values = ["1.25", "-0.75", None, ABSENT]
    samples = [v for value in values for v in [value] * 60]
    row = dict(records=3, count_V00=2, sum_V00=0.5, avg_V00=0.25)
    assert check_column(row, "V00", samples) == (2, 0.5, 0.25)
    with pytest.raises(AssertionError):
        check_column({**row, **fault}, "V00", samples)


def test_column_weights_require_all_sixty_positions():
    columns = [(1, 0, 0), (3, 12, 4)] + [(0, None, None)] * 58
    summary = combine(columns, (4, 3))
    assert not summary["column_counts_equal"]
    assert summary["equal_column_mean_differs"] and summary["populated_columns"] == 2
    for bad in [columns[:-1], [(1, 0, 0), (3, 12, 3)] + columns[2:]]:
        with pytest.raises(AssertionError):
            combine(bad, (4, 3))
    with pytest.raises(AssertionError):
        combine(columns, (4, 2))


@pytest.mark.parametrize(
    "fault", [None, "duplicate", "foreign", "missing", "truncated", "unindexed"]
)
def test_indexed_batches_preserve_both_sources_and_calendar_bounds(fault):
    fields = []
    samples = {"a": [1] * 1440, "b": [2] * 1440}
    ref = dict(object_ref=dict(object_id="site"), measurement_id="power")

    async def call(provider, tool, request, **kwargs):
        assert provider == "epri-query"
        assert request["group_by"] == ["t.DATASOURCE_ID"]
        assert request["filters"][-2:] == [
            dict(field="t.CREATE_TIME", op="gte", value="2024-02-29 00:00:00"),
            dict(field="t.CREATE_TIME", op="lt", value="2024-03-01 00:00:00"),
        ]
        assert len(request["aggregates"]) == 37
        if tool == "prepare_data_query":
            return dict(
                query_executed=False,
                execution_allowed=True,
                query_ref="p",
                scan_risk="low",
                limit=3,
                execution_plan=dict(
                    kind="sqlite_explain_query_plan",
                    uses_index=fault != "unindexed",
                    full_scan=False,
                    scan_aliases=[],
                ),
            )
        assert tool == "execute_data_query" and kwargs["expected_query_ref"] == "p"
        rows = []
        for source in ("b", "a"):
            value = samples[source][0]
            row = {"t.DATASOURCE_ID": source, "records": 24}
            for agg in request["aggregates"][1:]:
                row[agg["as"]] = {"count": 24, "avg": value, "sum": 24 * value}[
                    agg["op"]
                ]
                if source == "a" and agg["op"] == "count":
                    fields.append(agg["field"])
            rows.append(row)
        if fault == "duplicate":
            rows[1] = rows[0]
        if fault == "foreign":
            rows[0]["t.DATASOURCE_ID"] = "other"
        if fault == "missing":
            rows.pop()
        return dict(
            query_ref="p",
            query_executed=True,
            truncated=fault == "truncated",
            whole_result_returned=fault != "truncated",
            returned_rows=len(rows),
            rows=rows,
        )

    result = verify_columns(
        call,
        "main.plant",
        ref,
        datetime(2024, 2, 29, tzinfo=ZONE),
        samples,
        [(1440, 1), (1440, 2)],
    )
    if fault:
        with pytest.raises((ValueError, AssertionError)):
            asyncio.run(result)
    else:
        assert all(
            r["column_counts_equal"] and not r["equal_column_mean_differs"]
            for r in asyncio.run(result)
        )
        assert fields == [f"t.V{i:02d}" for i in range(60)]
