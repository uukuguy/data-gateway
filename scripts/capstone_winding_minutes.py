"""Check one out-of-region winding control, without exporting its identity or values."""

from datetime import datetime, timedelta, timezone

from scripts.capstone_alignment_evidence import compare_sources
from scripts.capstone_bucket_evidence import ABSENT
from scripts.capstone_plant_coverage import (
    compare_annual,
    minute_profiles,
    minute_summary,
    verify_hour_buckets,
    verify_minutes,
)
from scripts.capstone_year_boundary import MINUTE_FIELDS, check_raw_points

HOUR = timedelta(hours=1)


def calendar_profile(year, stamps, gaps, profile):
    first, stop = datetime(year, 1, 1), datetime(year + 1, 1, 1)
    leading = (stamps[0] - first) // HOUR
    trailing = (stop - stamps[-1]) // HOUR - 1
    internal = sum((b - a) // HOUR for a, b in gaps)
    absent = (leading + internal + trailing) * 60
    summary = minute_summary(profile)
    assert (stop - first) // HOUR * 60 == absent + summary["null_minutes"] + summary[
        "non_null_minutes"
    ]
    return dict(
        calendar_hours=(stop - first) // HOUR,
        leading_absent_hours=leading,
        internal_absent_hours=internal,
        trailing_absent_hours=trailing,
        internal_gaps=len(gaps),
        absent_minutes=absent,
        **summary,
    )


async def verify_window(gateway, ref, source, unit, left, right, records):
    size = (right - left) // HOUR
    assert 2 <= size <= 24
    samples = [
        v for i in range(size) for v in records.get(left + i * HOUR, [ABSENT] * 60)
    ]
    start = left.replace(tzinfo=timezone(timedelta(hours=8)))
    packet = await gateway(
        "query_object_series",
        metric_ref=ref,
        source_id=source,
        start_time=start.isoformat(),
        end_time=(start + size * HOUR).isoformat(),
        partial="insufficient_coverage",
        return_packet=True,
    )
    assert packet["provenance"]["source_id"] == source
    check_raw_points(packet["data"], start, source, samples, unit)
    q = packet["calculation"]
    missing = samples.count(ABSENT)
    assert q["expected_points"] == len(samples)
    assert q["unobserved_points"] == missing
    assert q["received_points"] == len(samples) - missing
    assert q["invalid_points"] == samples.count(None)
    assert q["missing_points"] == missing + samples.count(None)
    assert q["valid_points"] == len(samples) - q["missing_points"]
    assert q["off_grid_points"] == q["duplicate_records"] == 0
    await verify_hour_buckets(gateway, ref, source, start, samples, hit=False)
    return len(samples) - missing, missing


async def verify_control(call, gateway, db, table, key, code, unit, ref, entry):
    rows = db.execute(
        f"SELECT DATASOURCE_ID,CREATE_TIME,{','.join(MINUTE_FIELDS)} FROM {table} WHERE ID=? AND MEAS_TYPE=? LIMIT 10001",
        (key, code),
    ).fetchall()
    assert len(rows) <= 10000
    year = entry["year"]
    timeline, profiles = minute_profiles(rows, year, expected_sources=1)
    compare_annual(entry, timeline)
    await verify_minutes(
        call, entry["source_table"], key, profiles, measurement_id=code
    )
    ((source, (stamps, gaps)),) = timeline.items()
    summary = calendar_profile(year, stamps, gaps, profiles[source])
    records = {datetime.fromisoformat(stamp): values for _, stamp, *values in rows}
    # Probe both sides of interior gaps and one missing hour at each outer boundary.
    windows = list(gaps)
    if summary["leading_absent_hours"]:
        windows.append((stamps[0] - HOUR, stamps[0]))
    if summary["trailing_absent_hours"]:
        windows.append((stamps[-1] + HOUR, stamps[-1] + 2 * HOUR))
    assert len(windows) <= 8
    received = absent = 0
    for a, b in windows:
        data = await gateway(
            "discover_metric_sources",
            metric_ref=ref,
            start_time=a.isoformat() + "+08:00",
            end_time=b.isoformat() + "+08:00",
        )
        assert data["source_revision"] == ref["revision"]
        compare_sources(data, {})
        n, m = await verify_window(
            gateway,
            ref,
            source,
            unit,
            a - HOUR if a - HOUR in records else a,
            b + HOUR if b in records else b,
            records,
        )
        received += n
        absent += m
    return dict(
        **summary,
        checked_windows=len(windows),
        checked_raw_minutes=received,
        checked_absent_minutes=absent,
        checked_hour_buckets=(received + absent) // 60,
    ), source
