"""Cross-check the last and first hourly records of adjacent local partitions."""

from datetime import datetime, timedelta
from decimal import Decimal
import re

from scripts.capstone_alignment_evidence import align, compare_sources
from scripts.capstone_bucket_evidence import ABSENT, MINUTE, STATISTICS, check_buckets

MINUTE_FIELDS = tuple(f"V{i:02d}" for i in range(60))
BOUNDARY = datetime.fromisoformat("2025-01-01T00:00:00+08:00")


def check_raw_points(data, start, key, values, unit):
    assert data["unit"] == unit
    observed = ((i, v) for i, v in enumerate(values) if v is not ABSENT)
    for point, (i, value) in zip(data["points"], observed, strict=True):
        assert point["source_id"] == key
        assert datetime.fromisoformat(point["time"]) == start + timedelta(minutes=i)
        assert point["valid"] is (value is not None)
        if value is None:
            assert point["source_value"] is point["value"] is None
        else:
            assert Decimal(point["source_value"]) == Decimal(str(value))
            assert point["value"] == float(value)


def boundary_rows(db, tables, ref, sources, previous_hour_present):
    """Require the expected source set on each side, including the empty side."""
    result = {key: [] for key in sources}
    assert result and len(result) == len(sources)
    for table, offset in zip(tables, (-1, 0), strict=True):
        assert re.fullmatch("t_[a-f0-9]+", table)
        # Adjacent partitions may differ in the number of fractional second digits.
        stamp = BOUNDARY.replace(tzinfo=None) + timedelta(hours=offset)
        stop = stamp + timedelta(hours=1)
        rows = db.execute(
            f"SELECT CREATE_TIME,DATASOURCE_ID,{','.join(MINUTE_FIELDS)} FROM {table} WHERE ID=? AND MEAS_TYPE=? AND CREATE_TIME>=? AND CREATE_TIME<? LIMIT 3",
            (
                ref["object_ref"]["object_id"],
                ref["measurement_id"],
                str(stamp),
                str(stop),
            ),
        ).fetchall()
        assert all(datetime.fromisoformat(row[0]) == stamp for row in rows)
        values = {key: points for _, key, *points in rows}
        expected = set(result) if offset == 0 or previous_hour_present else set()
        assert len(rows) == len(values) and values.keys() == expected
        for key in result:
            result[key].extend(values.get(key, [ABSENT] * 60))
    return result


def check_origins(seed, clipped):
    for part in clipped:
        assert any(
            parent["stored"]
            and part["reused"]
            and parent["start"] <= part["start"] < part["end"] <= parent["end"]
            and parent["source_query_id"] == part["source_query_id"]
            and parent["acquired_at"] == part["acquired_at"]
            for parent in seed
        )


async def verify_boundary_discovery(gateway, ref, rows, table_prefix):
    """Compare one ten-minute scan with both half-open five-minute scans."""
    aligned = []
    reported = []
    for left, right in ((-5, 5), (-5, 0), (0, 5)):
        size = right - left
        start = BOUNDARY + left * MINUTE
        bounds = dict(
            start_time=start.isoformat(),
            end_time=(BOUNDARY + right * MINUTE).isoformat(),
        )
        samples = {key: values[60 + left : 60 + right] for key, values in rows.items()}
        observed = {
            key: points
            for key, points in samples.items()
            if any(v is not ABSENT for v in points)
        }
        data = await gateway("discover_metric_sources", metric_ref=ref, **bounds)
        assert data["source_revision"] == ref["revision"]
        assert (
            data["window_start"] == bounds["start_time"]
            and data["window_end"] == bounds["end_time"]
        )
        compare_sources(data, observed, size=size)
        reported.append(len(data["sources"]))
        for source in data["sources"]:
            points = observed[source["source_id"]]
            stamps = [
                start + i * MINUTE
                for i, value in enumerate(points)
                if value is not ABSENT
            ]
            assert datetime.fromisoformat(source["first_time"]) == stamps[0]
            assert datetime.fromisoformat(source["last_time"]) == stamps[-1]
            assert source["tables"] == sorted(
                {table_prefix + str(stamp.year) for stamp in stamps}
            )
            good = [
                i
                for i, value in enumerate(points)
                if value is not ABSENT and value is not None
            ]
            gap = max(b - a - 1 for a, b in zip([-1] + good, good + [size]))
            assert source["coverage"]["longest_invalid_run_points"] == gap
            assert source["coverage"]["valid_ratio"] == len(good) / size
        if len(rows) > 1:
            reasons = []
            for points in samples.values():
                received = [v for v in points if v is not ABSENT]
                valid = sum(v is not None for v in received)
                if not received:
                    reasons.append("no_records")
                elif not valid:
                    reasons.append("no_valid_samples")
                else:
                    reasons.append("insufficient_coverage" if valid < size else None)
            aligned.append(
                await align(
                    gateway,
                    bounds,
                    [(ref, key) for key in samples],
                    list(samples.values()),
                    reasons,
                )
            )
    report = dict(
        reported_sources=reported[0],
        previous_year_sources=reported[1],
        new_year_sources=reported[2],
    )
    if aligned:
        assert aligned[0] == aligned[1] + aligned[2]
        report.update(
            common_minutes=aligned[0],
            previous_year_common_minutes=aligned[1],
            new_year_common_minutes=aligned[2],
        )
    return report


async def verify_year_boundary(
    gateway, ref, db, tables, sources, unit, *, table_prefix, previous_hour_present
):
    rows = boundary_rows(db, tables, ref, sources, previous_hour_present)
    calendars = {
        "hour": [
            BOUNDARY - timedelta(hours=1),
            BOUNDARY,
            BOUNDARY + timedelta(hours=1),
        ],
        "day": [BOUNDARY - timedelta(days=1), BOUNDARY, BOUNDARY + timedelta(days=1)],
        "month": [
            BOUNDARY.replace(year=2024, month=12),
            BOUNDARY,
            BOUNDARY.replace(month=2),
        ],
    }
    received = absent = nulls = 0
    for key, values in rows.items():
        samples = values[55:65]
        missing = samples.count(ABSENT)
        invalid = samples.count(None)
        assert missing == (0 if previous_hour_present else 5)
        assert any(v is not None for v in samples[5:])
        received += 10 - missing
        absent += missing
        nulls += invalid
        start = BOUNDARY - 5 * MINUTE
        args = dict(metric_ref=ref, source_id=key, return_packet=True)
        window = dict(
            start_time=start.isoformat(), end_time=(BOUNDARY + 5 * MINUTE).isoformat()
        )
        raw = await gateway(
            "query_object_series",
            **args,
            **window,
            partial="insufficient_coverage" if missing + invalid else None,
        )
        assert raw["provenance"]["source_id"] == key
        check_raw_points(raw["data"], start, key, samples, unit)
        q = raw["calculation"]
        assert q["expected_points"] == 10 and q["received_points"] == 10 - missing
        assert (
            q["valid_points"] == 10 - missing - invalid
            and q["invalid_points"] == invalid
        )
        assert (
            q["unobserved_points"] == missing
            and q["missing_points"] == missing + invalid
        )
        assert q["duplicate_records"] == q["off_grid_points"] == 0
        seed = await gateway(
            "query_object_series",
            **args,
            start_time=(BOUNDARY - 6 * MINUTE).isoformat(),
            end_time=(BOUNDARY + 6 * MINUTE).isoformat(),
            statistics=STATISTICS,
            cache_mode="use",
            partial="query_partial" if missing or None in values[54:66] else None,
        )
        cache = seed["data"][0]["result"]["calculation"]["cache"]
        assert cache["intervals_complete"] and cache["interval_count"] == len(
            cache["intervals"]
        )
        for resolution, edges in calendars.items():
            for mode in ("bypass", "use") if resolution == "hour" else ("use",):
                packet = await gateway(
                    "query_object_series",
                    **args,
                    **window,
                    statistics=STATISTICS,
                    resolution=resolution,
                    cache_mode=mode,
                    partial="query_partial" if missing + invalid else None,
                )
                check_buckets(
                    packet,
                    key,
                    start,
                    samples,
                    resolution,
                    edges,
                    hit=mode == "use" and previous_hour_present,
                    refetched_until=BOUNDARY
                    if mode == "use" and not previous_hour_present
                    else None,
                )
                if mode == "use":
                    intervals = packet["data"][0]["result"]["calculation"]["cache"][
                        "intervals"
                    ]
                    check_origins(
                        cache["intervals"],
                        [part for part in intervals if part["reused"]],
                    )
    return dict(
        discovery=await verify_boundary_discovery(gateway, ref, rows, table_prefix),
        sources=len(rows),
        received_minutes=received,
        unobserved_minutes=absent,
        null_minutes=nulls,
        clipped_cache_resolutions=list(calendars),
        bypass_hour_verified=True,
        cache_origins_verified=True,
        clipped_cache_status="hit" if previous_hour_present else "partial_hit",
        empty_minutes_refetched_per_query=0 if previous_hour_present else 5,
    )
