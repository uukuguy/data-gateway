"""Validate strict comparisons with observed test boundaries, never operational limits."""

from collections import Counter
from datetime import datetime

from scripts.capstone_bucket_evidence import ABSENT, MINUTE, STATISTICS, check_buckets
from scripts.capstone_plant_daily import ZONE

WITH_THRESHOLD = [*STATISTICS, "above_count", "above_days"]


def observed_boundaries(stream):
    valid = sorted(v for v in stream if v is not ABSENT and v is not None)
    assert valid
    return valid[(len(valid) - 1) // 2], valid[-1]


def check_threshold(data, start, stream, boundary, *, require_equal=True):
    """Recompute by Beijing date, separately retaining decimal comparison evidence."""
    observed = Counter()
    above = Counter()
    exact = Counter()
    equal = 0
    for i, v in enumerate(stream):
        if v is ABSENT or v is None:
            continue
        date = (start + i * MINUTE).astimezone(ZONE).date()
        observed[date] += 1
        equal += float(v) == float(boundary)
        if float(v) > float(boundary):
            above[date] += 1
        if v > boundary:
            exact[date] += 1
    if require_equal:
        assert equal > 0

    def check(stats, count, hits, days):
        assert stats["count"] == count
        assert type(stats["above_count"]) is int and stats["above_count"] == hits
        assert type(stats["above_days"]) is int and stats["above_days"] == days

    check(data["summary"], observed.total(), above.total(), len(above))
    daily = []
    for point in data["points"]:
        date = datetime.fromisoformat(point["start_time"]).astimezone(ZONE).date()
        check(point["statistics"], observed[date], above[date], int(above[date] > 0))
        daily.append(above[date] if observed[date] else None)
    return dict(
        equal_minutes=equal,
        above_count=above.total(),
        above_days=len(above),
        daily_above_minutes=daily,
        decimal_above_count=exact.total(),
        decimal_above_days=len(exact),
        daily_decimal_counts_match=above == exact,
    )


async def verify_upper_boundary(gateway, ref, key, stream, edges, maximum):
    packet = await gateway(
        "query_database_series",
        mapping=ref["mapping_id"],
        object_id=ref["object_ref"]["object_id"],
        measurement_id=ref["measurement_id"],
        source_id=key,
        statistics=WITH_THRESHOLD,
        threshold=float(maximum),
        start_time=edges[0].isoformat(),
        end_time=edges[-1].isoformat(),
        resolution="day",
        cache_mode="bypass",
        partial="query_partial",
        return_packet=True,
    )
    check_buckets(packet, key, edges[0], stream, "day", edges, hit=False)
    (entry,) = packet["data"]
    assert entry["query"]["threshold"] == float(maximum)
    result = entry["result"]
    assert result["provenance"]["source_revision"] == ref["revision"]
    report = check_threshold(result["data"], edges[0], stream, maximum)
    assert report["above_count"] == report["decimal_above_count"] == 0
    return report
