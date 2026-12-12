"""Recompute plant means from bounded native MCP column aggregates."""

from decimal import Decimal
from math import fsum, isclose

from scripts.capstone_bucket_evidence import ABSENT, MINUTE
from scripts.capstone_region_evidence import execute
from scripts.capstone_source_pairs import number
from scripts.capstone_year_boundary import MINUTE_FIELDS


def window_filters(ref, start, size):
    left = start.replace(tzinfo=None)
    return [
        dict(field="t.ID", op="eq", value=ref["object_ref"]["object_id"]),
        dict(field="t.MEAS_TYPE", op="eq", value=ref["measurement_id"]),
        dict(field="t.CREATE_TIME", op="gte", value=str(left)),
        dict(field="t.CREATE_TIME", op="lt", value=str(left + size * MINUTE)),
    ]


def request_for(table, ref, start, size, fields):
    return dict(
        table=table,
        group_by=["t.DATASOURCE_ID"],
        filters=window_filters(ref, start, size),
        aggregates=[{"op": "count", "field": "*", "as": "records"}]
        + [
            {"op": op, "field": "t." + field, "as": op + "_" + field}
            for field in fields
            for op in ("count", "sum", "avg")
        ],
        limit=3,
    )


def close(actual, expected):
    return isclose(float(number(actual)), float(expected), rel_tol=1e-12, abs_tol=1e-12)


def check_column(row, field, samples):
    pos = int(field[1:])
    observed = [v for v in samples[pos::60] if v is not ABSENT]
    valid = [number(v) for v in observed if v is not None]
    count, total, average = (row[op + "_" + field] for op in ("count", "sum", "avg"))
    assert row["records"] == len(observed)
    assert type(count) is int and count == len(valid)
    if not count:
        assert total is None and average is None
        return (0, None, None)
    expected = sum(valid, Decimal(0))
    assert close(total, expected) and close(average, expected / count)
    return count, float(total), float(average)


def combine(columns, sql):
    assert len(columns) == 60
    populated = [(n, s, a) for n, s, a in columns if n]
    count = sum(n for n, _, _ in populated)
    assert count == sql[0] and count > 0
    total = fsum(s for _, s, _ in populated)
    weighted = fsum(n * a for n, _, a in populated)
    assert close(total / count, sql[1]) and close(weighted / count, sql[1])
    equal = fsum(a for _, _, a in populated) / len(populated)
    return dict(
        valid_minutes=count,
        populated_columns=len(populated),
        column_counts_equal=len({n for n, _, _ in populated}) == 1,
        equal_column_mean_differs=not close(equal, sql[1]),
        sum_and_weighted_mean_verified=True,
    )


async def verify_columns(call, table, ref, start, samples, sql):
    (size,) = {len(v) for v in samples.values()}
    assert size in (1440, 4320) and len(samples) == 2
    columns = {key: [] for key in samples}
    # Group key, row count and three aggregates per minute make 38 outputs.
    for offset in range(0, 60, 12):
        fields = MINUTE_FIELDS[offset : offset + 12]
        request = request_for(table, ref, start, size, fields)
        rows = await execute(call, request, require_index=True)
        assert (
            len(rows) == len(samples)
            and {r["t.DATASOURCE_ID"] for r in rows} == samples.keys()
        )
        for row in rows:
            key = row["t.DATASOURCE_ID"]
            columns[key].extend(
                check_column(row, field, samples[key]) for field in fields
            )
    return [
        combine(values, expected)
        for values, expected in zip(columns.values(), sql, strict=True)
    ]
