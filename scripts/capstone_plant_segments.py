"""Check that clipped day buckets can reconstruct one source's distinct dates."""

from collections import Counter
from datetime import datetime

from scripts.capstone_bucket_evidence import ABSENT, MINUTE, check_buckets
from scripts.capstone_plant_daily import ZONE
from scripts.capstone_plant_thresholds import WITH_THRESHOLD, check_threshold


def split_offset(stream, boundary):
    """Choose an observed hit as the right segment's inclusive start."""
    for base in range(0, len(stream), 1440):
        hits = [
            base + i
            for i, v in enumerate(stream[base : base + 1440])
            if v is not ABSENT and v is not None and float(v) > float(boundary)
        ]
        if len(hits) >= 2:
            return hits[len(hits) // 2]
    return None


def by_date(data):
    valid, above = Counter(), Counter()
    for point in data["points"]:
        day = datetime.fromisoformat(point["start_time"]).astimezone(ZONE).date()
        stats = point["statistics"]
        valid[day] += stats["count"]
        above[day] += stats["above_count"]
    return valid, above


def reconcile(whole, segments):
    """Validate identities and contiguous evidence before combining day counts."""
    baseline = whole["result"]
    target = baseline["data"]
    cursor = whole["query"]["start_time"]
    seen = {baseline["provenance"]["request_id"]}
    valid, above = Counter(), Counter()
    naive_days = 0
    for entry in segments:
        query, result = entry["query"], entry["result"]
        origin, data = result["provenance"], result["data"]
        for name in (
            "source_id",
            "source_revision",
            "database_mapping",
            "source_object_id",
            "source_measurement_id",
        ):
            assert origin[name] == baseline["provenance"][name], (
                f"segment mismatch: {name}"
            )
        assert origin["request_id"] and origin["request_id"] not in seen
        seen.add(origin["request_id"])
        assert data["unit"] == target["unit"] and data["data_ref"] == target["data_ref"]
        assert (
            query["threshold"]
            == result["calculation"]["threshold"]
            == whole["query"]["threshold"]
        )
        assert query["start_time"] == cursor == data["points"][0]["window_start"]
        cursor = query["end_time"]
        assert cursor == data["points"][-1]["window_end"]
        counts, hits = by_date(data)
        valid.update(counts)
        above.update(hits)
        naive_days += data["summary"]["above_days"]
    assert cursor == whole["query"]["end_time"]
    expected_valid, expected_hits = by_date(target)
    assert dict(valid) == dict(expected_valid) and dict(above) == dict(expected_hits)
    distinct = sum(count > 0 for count in above.values())
    assert above.total() == target["summary"]["above_count"]
    assert distinct == target["summary"]["above_days"]
    return dict(
        segments=len(segments),
        summed_above_days=naive_days,
        distinct_above_days=distinct,
        daily_counts_verified=True,
    )


async def verify_segments(gateway, ref, key, stream, edges, boundary, whole):
    cut = split_offset(stream, boundary)
    if cut is None:
        return None
    segments = []
    for lo, hi in ((0, cut), (cut, len(stream))):
        start, end = edges[0] + lo * MINUTE, edges[0] + hi * MINUTE
        values = stream[lo:hi]
        missing = any(v is None or v is ABSENT for v in values)
        packet = await gateway(
            "query_object_series",
            metric_ref=ref,
            source_id=key,
            statistics=WITH_THRESHOLD,
            threshold=float(boundary),
            start_time=start.isoformat(),
            end_time=end.isoformat(),
            resolution="day",
            cache_mode="bypass",
            partial="query_partial" if missing else None,
            return_packet=True,
        )
        check_buckets(
            packet,
            key,
            start,
            values,
            "day",
            edges[lo // 1440 : (hi - 1) // 1440 + 2],
            hit=False,
        )
        (entry,) = packet["data"]
        check_threshold(
            entry["result"]["data"], start, values, boundary, require_equal=False
        )
        segments.append(entry)
    report = reconcile(whole, segments)
    assert report["summed_above_days"] == report["distinct_above_days"] + 1
    return report
