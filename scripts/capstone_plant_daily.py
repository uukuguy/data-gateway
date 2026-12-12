"""Reconcile local plant daily means without exporting readings or mixing sources."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from itertools import groupby
from math import fsum, isclose
import re

from scripts.capstone_alignment_evidence import align
from scripts.capstone_bucket_evidence import ABSENT, MINUTE, STATISTICS, check_buckets
from scripts.capstone_source_pairs import number
from scripts.capstone_year_boundary import MINUTE_FIELDS, check_raw_points

HOUR = timedelta(hours=1)
DAY = 24 * HOUR
ZONE = timezone(timedelta(hours=8))


def select_days(rows, keys):
    """Select controls by calendar position, keeping absent rows distinct from NULLs."""
    assert len(set(keys)) == len(keys) == 2
    chosen = {}
    worst = 0
    best_hours = 0
    previous = None
    empty = None
    for date, group in groupby(rows, lambda row: datetime.fromisoformat(row[0]).date()):
        midnight = datetime.combine(date, datetime.min.time())
        if previous is not None:
            assert previous < midnight and previous.year == date.year
            if empty is None and midnight - previous > DAY:
                empty = previous + DAY
        previous = midnight
        samples = {key: [ABSENT] * 1440 for key in keys}
        seen = set()
        for stamp, key, *values in group:
            time = datetime.fromisoformat(stamp)
            assert key in samples and len(values) == 60
            assert time == midnight + time.hour * HOUR and (key, time) not in seen
            seen.add((key, time))
            samples[key][time.hour * 60 : (time.hour + 1) * 60] = values
        case = midnight.replace(tzinfo=ZONE), samples
        if len(seen) != 48:
            a, b = (samples[key] for key in keys)
            if (
                len(seen) > best_hours
                and None not in a
                and None not in b
                and all(
                    (x is ABSENT) == (y is ABSENT) for x, y in zip(a, b, strict=True)
                )
            ):
                chosen["missing_hours"] = case
                best_hours = len(seen)
            continue
        # All 48 records exist. Require some valid readings in every hour so
        # the control isolates unequal weights from entirely empty hours.
        if any(
            all(v is None for v in row[i : i + 60])
            for row in samples.values()
            for i in range(0, 1440, 60)
        ):
            chosen.setdefault("null_hour", case)
            continue
        missing = sum(row.count(None) for row in samples.values())
        if not missing:
            chosen.setdefault("complete", case)
        elif missing > worst:
            chosen["partial"] = case
            worst = missing
    # The supplied rows span an annual partition. Prefer an interior day,
    # otherwise verify the first whole day beyond its last observed date.
    if (
        empty is None
        and previous is not None
        and (previous + DAY).year == previous.year
    ):
        empty = previous + DAY
    if empty is not None:
        chosen["empty_day"] = (
            empty.replace(tzinfo=ZONE),
            {key: [ABSENT] * 1440 for key in keys},
        )
    assert {"complete", "partial"} <= chosen.keys()
    return chosen


def mean(values):
    assert values
    return sum(values, Decimal(0)) / len(values)


def sql_means(db, table, ref, keys, start, *, expected_positions=1440, days=1):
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
            str(left + days * DAY),
            *keys,
        ),
    ).fetchone()
    total, na, avg_a, nb, avg_b, common, paired_a, paired_b = row
    assert total == expected_positions
    return (na, avg_a, common, paired_a), (nb, avg_b, common, paired_b)


def reconcile(values, other, hours, day, sql):
    """Use gateway raw decimals to verify statistics and independently restrict support."""
    assert len(values) == len(other) == 1440 and len(hours) == 24
    valid = [number(v) for v in values if v is not None and v is not ABSENT]
    shared = [
        number(x)
        for x, y in zip(values, other, strict=True)
        if x is not None and y is not None and x is not ABSENT and y is not ABSENT
    ]
    expected = mean(valid)
    paired = mean(shared)
    assert (len(valid), len(shared)) == (sql[0], sql[2])
    assert isclose(sql[1], float(expected), rel_tol=1e-12, abs_tol=1e-12)
    assert isclose(sql[3], float(paired), rel_tol=1e-12, abs_tol=1e-12)
    assert sum(h["count"] for h in hours) == day["count"] == len(valid)
    for i, h in enumerate(hours):
        assert h["count"] == sum(
            v is not ABSENT and v is not None for v in values[i * 60 : (i + 1) * 60]
        )
        assert (h["mean"] is None) == (h["count"] == 0)
    contributing = [h for h in hours if h["count"]]
    weighted = fsum(h["mean"] * h["count"] for h in contributing) / len(valid)
    for observed in (day["mean"], weighted):
        assert isclose(observed, float(expected), rel_tol=1e-12, abs_tol=1e-12)
    equal_hours = fsum(h["mean"] for h in contributing) / len(contributing)
    return dict(
        valid_minutes=len(valid),
        null_minutes=values.count(None),
        unobserved_minutes=values.count(ABSENT),
        contributing_hours=len(contributing),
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


def reason(window):
    missing, nulls = window.count(ABSENT), window.count(None)
    if missing == len(window):
        return "no_records"
    if missing + nulls == len(window):
        return "no_valid_samples"
    return "insufficient_coverage" if missing or nulls else None


def minute_slices(samples):
    assert samples
    # Balance the slices so a missing last neighbor is not queried alone.
    parts = (len(samples) + 239) // 240
    edges = [len(samples) * i // parts for i in range(parts + 1)]
    for i, end in zip(edges, edges[1:]):
        window = samples[i:end]
        if reason(window) == "no_valid_samples" and ABSENT in window:
            # Unavailable replies have counts but no timestamps. Verify each
            # contiguous kind separately so counts can locate every minute.
            for _, positions in groupby(
                range(i, end), key=lambda n: samples[n] is ABSENT
            ):
                indices = list(positions)
                yield indices[0], samples[indices[0] : indices[-1] + 1]
        else:
            yield i, window


async def read_minutes(gateway, ref, key, start, samples, unit):
    args = dict(metric_ref=ref, source_id=key, return_packet=True)
    raw = []
    for i, window in minute_slices(samples):
        left = start + i * MINUTE
        gap = reason(window)
        unavailable = gap if gap in ("no_records", "no_valid_samples") else None
        packet = await gateway(
            "query_object_series",
            **args,
            start_time=left.isoformat(),
            end_time=(left + len(window) * MINUTE).isoformat(),
            partial=None if unavailable else gap,
            unavailable=unavailable,
        )
        assert packet["provenance"]["source_id"] == key
        q = packet["calculation"]
        assert q["expected_points"] == len(window)
        assert q["unobserved_points"] == window.count(ABSENT)
        assert q["received_points"] == len(window) - q["unobserved_points"]
        assert q["invalid_points"] == window.count(None)
        assert q["missing_points"] == q["invalid_points"] + q["unobserved_points"]
        assert q["valid_points"] == len(window) - q["missing_points"]
        assert q["off_grid_points"] == q["duplicate_records"] == 0
        if unavailable:
            assert not packet["data"]
            raw.extend([ABSENT if unavailable == "no_records" else None] * len(window))
        else:
            check_raw_points(packet["data"], left, key, window, unit)
            points = iter(packet["data"]["points"])
            raw.extend(
                ABSENT if v is ABSENT else next(points)["source_value"] for v in window
            )
    return raw


async def read_day(gateway, ref, key, start, samples):
    assert len(samples) == 1440
    args = dict(metric_ref=ref, source_id=key, return_packet=True)
    raw = await read_minutes(gateway, ref, key, start, samples, "MW")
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
            partial="query_partial" if reason(samples) else None,
        )
        edges = [start + i * step for i in range(DAY // step + 1)]
        check_buckets(packet, key, start, samples, resolution, edges, hit=False)
        stats[resolution] = [
            p["statistics"] for p in packet["data"][0]["result"]["data"]["points"]
        ]
    return raw, stats["hour"], stats["day"][0]


async def verify_daily_means(gateway, ref, db, table, keys, native):
    assert re.fullmatch(r"t_[a-f0-9]+", table)
    rows = db.execute(
        f"SELECT CREATE_TIME,DATASOURCE_ID,{','.join(MINUTE_FIELDS)} FROM {table} WHERE ID=? AND MEAS_TYPE=? ORDER BY CREATE_TIME,DATASOURCE_ID",
        (ref["object_ref"]["object_id"], ref["measurement_id"]),
    )
    controls = select_days(rows, keys)
    assert {"missing_hours", "empty_day"} <= controls.keys()
    results = {}
    for kind, (start, samples) in controls.items():
        positions = sum(
            any(samples[k][i] is not ABSENT for k in keys) for i in range(1440)
        )
        sql = sql_means(db, table, ref, keys, start, expected_positions=positions)
        if kind == "empty_day":
            assert sql == ((0, None, 0, None),) * 2
            results[kind] = await verify_empty_day(gateway, ref, keys, start)
            continue
        a, b = [await read_day(gateway, ref, key, start, samples[key]) for key in keys]
        summaries = [
            reconcile(x[0], y[0], x[1], x[2], expected)
            for (x, y), expected in zip(((a, b), (b, a)), sql, strict=True)
        ]
        assert summaries[0]["paired_minutes"] == summaries[1]["paired_minutes"]
        if kind == "partial":
            columns = await native(start, samples, sql)
            for summary, column in zip(summaries, columns, strict=True):
                assert summary["valid_minutes"] == column["valid_minutes"]
                summary["native_columns"] = column
        if kind in ("missing_hours", "null_hour"):
            aligned = 0
            for i in range(0, 1440, 240):
                windows = [samples[k][i : i + 240] for k in keys]
                aligned += await align(
                    gateway,
                    dict(
                        start_time=(start + i * MINUTE).isoformat(),
                        end_time=(start + (i + 240) * MINUTE).isoformat(),
                    ),
                    [(ref, k) for k in keys],
                    windows,
                    [reason(w) for w in windows],
                )
            assert aligned == summaries[0]["paired_minutes"]
            for summary in summaries:
                summary["aligned_common_minutes"] = aligned
        results[kind] = summaries
    return results


async def verify_empty_day(gateway, ref, keys, start):
    bounds = dict(start_time=start.isoformat(), end_time=(start + DAY).isoformat())
    sources = await gateway("discover_metric_sources", metric_ref=ref, **bounds)
    assert (
        sources["scan_complete"]
        and not sources["sources"]
        and not sources["missing_tables"]
    )
    for key in keys:
        for options in (
            {},
            dict(statistics=STATISTICS, resolution="day", cache_mode="bypass"),
        ):
            packet = await gateway(
                "query_object_series",
                metric_ref=ref,
                source_id=key,
                **bounds,
                **options,
                unavailable="no_records",
                return_packet=True,
            )
            result = packet["data"][0]["result"] if options else packet
            assert result["status"] == "unavailable" and not result["data"]
            q = result["calculation"]
            assert q["expected_points"] == q["unobserved_points"] == 1440
            assert q["invalid_points"] == q["valid_points"] == q["received_points"] == 0
    return dict(
        sources_checked=len(keys),
        unobserved_minutes_per_source=1440,
        mean_available=False,
    )
