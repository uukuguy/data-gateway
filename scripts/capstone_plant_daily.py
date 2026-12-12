"""Reconcile local plant daily means without exporting readings or mixing sources."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from itertools import groupby
from math import fsum, isclose
import re

from scripts.capstone_bucket_evidence import MINUTE, STATISTICS, check_buckets
from scripts.capstone_source_pairs import number
from scripts.capstone_year_boundary import MINUTE_FIELDS, check_raw_points

HOUR = timedelta(hours=1)
DAY = 24 * HOUR
ZONE = timezone(timedelta(hours=8))


def select_days(rows, keys):
    """Keep the first complete day and the day with most nulls among comparable hours."""
    assert len(set(keys)) == len(keys) == 2
    chosen = {}
    worst = 0
    for date, group in groupby(rows, lambda row: datetime.fromisoformat(row[0]).date()):
        midnight = datetime.combine(date, datetime.min.time())
        samples = {key: [] for key in keys}
        seen = set()
        for stamp, key, *values in group:
            time = datetime.fromisoformat(stamp)
            assert key in samples and len(values) == 60
            assert time == midnight + time.hour * HOUR and (key, time) not in seen
            seen.add((key, time))
            assert time.hour * 60 >= len(samples[key])
            samples[key].extend(values)
        if len(seen) != 48:
            continue
        # All 48 records exist. Require some valid readings in every hour so
        # the control isolates unequal weights from entirely empty hours.
        if any(
            all(v is None for v in row[i : i + 60])
            for row in samples.values()
            for i in range(0, 1440, 60)
        ):
            continue
        missing = sum(row.count(None) for row in samples.values())
        case = midnight.replace(tzinfo=ZONE), samples
        if not missing:
            chosen.setdefault("complete", case)
        elif missing > worst:
            chosen["partial"] = case
            worst = missing
    assert set(chosen) == {"complete", "partial"}
    return chosen


def mean(values):
    assert values
    return sum(values, Decimal(0)) / len(values)


def sql_means(db, table, ref, keys, start):
    """Unpivot by physical column, pairing only equal timestamps and minute offsets."""
    assert re.fullmatch(r"t_[a-f0-9]+", table)
    assert len(keys) == 2 and keys[0] != keys[1]
    columns = ",".join(MINUTE_FIELDS)
    minutes = " UNION ALL ".join(
        f"SELECT CREATE_TIME,{i},DATASOURCE_ID,{field} FROM selected"
        for i, field in enumerate(MINUTE_FIELDS)
    )
    left = start.replace(tzinfo=None)
    row = db.execute(
        f"""
        WITH selected AS (
            SELECT CREATE_TIME,DATASOURCE_ID,{columns} FROM {table}
            WHERE ID=? AND MEAS_TYPE=? AND CREATE_TIME>=? AND CREATE_TIME<?
        ), minutes(stamp,pos,source,value) AS ({minutes}),
        pairs AS (
            SELECT stamp,pos,
                MAX(CASE WHEN source=? THEN value END) AS a,
                MAX(CASE WHEN source=? THEN value END) AS b
            FROM minutes GROUP BY stamp,pos
        )
        SELECT COUNT(*), COUNT(a), AVG(a), COUNT(b), AVG(b),
            COUNT(CASE WHEN a IS NOT NULL AND b IS NOT NULL THEN 1 END),
            AVG(CASE WHEN b IS NOT NULL THEN a END),
            AVG(CASE WHEN a IS NOT NULL THEN b END) FROM pairs
        """,
        (
            ref["object_ref"]["object_id"],
            ref["measurement_id"],
            str(left),
            str(left + DAY),
            *keys,
        ),
    ).fetchone()
    total, na, avg_a, nb, avg_b, common, paired_a, paired_b = row
    assert total == 1440
    return (na, avg_a, common, paired_a), (nb, avg_b, common, paired_b)


def reconcile(values, other, hours, day, sql):
    """Use gateway raw decimals to verify statistics and independently restrict support."""
    assert len(values) == len(other) == 1440 and len(hours) == 24
    valid = [number(v) for v in values if v is not None]
    shared = [
        number(x)
        for x, y in zip(values, other, strict=True)
        if x is not None and y is not None
    ]
    expected = mean(valid)
    paired = mean(shared)
    assert (len(valid), len(shared)) == (sql[0], sql[2])
    assert isclose(sql[1], float(expected), rel_tol=1e-12, abs_tol=1e-12)
    assert isclose(sql[3], float(paired), rel_tol=1e-12, abs_tol=1e-12)
    assert sum(h["count"] for h in hours) == day["count"] == len(valid)
    weighted = fsum(h["mean"] * h["count"] for h in hours) / len(valid)
    for observed in (day["mean"], weighted):
        assert isclose(observed, float(expected), rel_tol=1e-12, abs_tol=1e-12)
    equal_hours = fsum(h["mean"] for h in hours) / 24
    return dict(
        valid_minutes=len(valid),
        null_minutes=1440 - len(valid),
        paired_minutes=len(shared),
        excluded_valid_minutes=len(valid) - len(shared),
        sql_daily_and_paired_means_verified=True,
        weighted_hourly_matches_daily=True,
        equal_hourly_differs=not isclose(
            equal_hours, float(expected), rel_tol=1e-12, abs_tol=1e-12
        ),
        paired_mean_differs=not isclose(
            float(paired), float(expected), rel_tol=1e-12, abs_tol=1e-12
        ),
    )


async def read_day(gateway, ref, key, start, samples):
    args = dict(metric_ref=ref, source_id=key, return_packet=True)
    raw = []
    for i in range(0, 1440, 240):
        window = samples[i : i + 240]
        left = start + i * MINUTE
        packet = await gateway(
            "query_object_series",
            **args,
            start_time=left.isoformat(),
            end_time=(left + len(window) * MINUTE).isoformat(),
            partial="insufficient_coverage" if None in window else None,
        )
        assert packet["provenance"]["source_id"] == key
        check_raw_points(packet["data"], left, key, window, "MW")
        q = packet["calculation"]
        assert q["expected_points"] == q["received_points"] == len(window)
        assert q["invalid_points"] == q["missing_points"] == window.count(None)
        assert q["valid_points"] == len(window) - window.count(None)
        assert (
            q["off_grid_points"]
            == q["duplicate_records"]
            == q["unobserved_points"]
            == 0
        )
        raw.extend(point["source_value"] for point in packet["data"]["points"])
    stats = {}
    for resolution, step in (("hour", HOUR), ("day", DAY)):
        packet = await gateway(
            "query_object_series",
            **args,
            start_time=start.isoformat(),
            end_time=(start + DAY).isoformat(),
            statistics=STATISTICS,
            resolution=resolution,
            cache_mode="bypass",
            partial="query_partial" if None in samples else None,
        )
        edges = [start + i * step for i in range(DAY // step + 1)]
        check_buckets(packet, key, start, samples, resolution, edges, hit=False)
        stats[resolution] = [
            p["statistics"] for p in packet["data"][0]["result"]["data"]["points"]
        ]
    return raw, stats["hour"], stats["day"][0]


async def verify_daily_means(gateway, ref, db, table, keys):
    assert re.fullmatch(r"t_[a-f0-9]+", table)
    rows = db.execute(
        f"SELECT CREATE_TIME,DATASOURCE_ID,{','.join(MINUTE_FIELDS)} FROM {table} WHERE ID=? AND MEAS_TYPE=? ORDER BY CREATE_TIME,DATASOURCE_ID",
        (ref["object_ref"]["object_id"], ref["measurement_id"]),
    )
    controls = select_days(rows, keys)
    results = {}
    for kind, (start, samples) in controls.items():
        a, b = [await read_day(gateway, ref, key, start, samples[key]) for key in keys]
        sql = sql_means(db, table, ref, keys, start)
        summaries = [
            reconcile(x[0], y[0], x[1], x[2], expected)
            for (x, y), expected in zip(((a, b), (b, a)), sql, strict=True)
        ]
        assert summaries[0]["paired_minutes"] == summaries[1]["paired_minutes"]
        results[kind] = summaries
    return results
