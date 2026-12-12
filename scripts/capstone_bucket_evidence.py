"""Independent checks for minute observations in local SQLite acceptance windows."""

from datetime import datetime, timedelta
from math import fsum, isclose

ABSENT = object()
MINUTE = timedelta(minutes=1)
STATISTICS = ["count", "mean", "min", "max"]


def check_buckets(packet, key, start, samples, resolution, edges, *, hit=True):
    """Compare explicit calendar edges and SQL sample positions with every slice."""
    (entry,) = packet["data"]
    result = entry["result"]
    assert result["provenance"]["source_id"] == key
    data, quality = result["data"], result["calculation"]
    assert data["resolution"] == quality["resolution"] == resolution
    end = start + len(samples) * MINUTE

    def check_slice(left, right, counts, stats=ABSENT):
        offset, rem = divmod(left - start, MINUTE)
        size, tail = divmod(right - left, MINUTE)
        assert not rem and not tail and start <= left < right <= end
        rows = samples[offset : offset + size]
        received = sum(v is not ABSENT for v in rows)
        valid = [
            (float(v), left + i * MINUTE)
            for i, v in enumerate(rows)
            if v is not ABSENT and v is not None
        ]
        assert counts["expected_points"] == size
        assert counts["received_points"] == received
        assert counts["valid_points"] == len(valid)
        assert counts["invalid_points"] == received - len(valid)
        assert counts["unobserved_points"] == size - received
        assert counts["off_grid_points"] == 0
        if stats is ABSENT:
            return
        assert isinstance(stats, dict)
        assert counts["duplicate_records"] == 0
        assert counts["missing_points"] == size - len(valid)
        assert counts["coverage"] == ("complete" if len(valid) == size else "partial")
        assert stats["count"] == len(valid)
        if not valid:
            assert stats["min"] is stats["max"] is stats["mean"] is None
            return
        assert isclose(
            stats["mean"],
            fsum(v for v, _ in valid) / len(valid),
            rel_tol=1e-12,
            abs_tol=1e-12,
        )
        for label, operation in (("min", min), ("max", max)):
            value, stamp = operation(valid, key=lambda pair: pair[0])
            assert stats[label]["value"] == value
            assert datetime.fromisoformat(stats[label]["time"]) == stamp

    check_slice(start, end, quality, data["summary"])
    assert result["status"] == ("ok" if quality["coverage"] == "complete" else "partial")
    assert edges[0] <= start < end <= edges[-1]
    for point, a, b in zip(data["points"], edges[:-1], edges[1:], strict=True):
        left, right = max(start, a), min(end, b)
        assert (
            point["start_time"] == a.isoformat() and point["end_time"] == b.isoformat()
        )
        assert (
            point["window_start"] == left.isoformat()
            and point["window_end"] == right.isoformat()
        )
        assert point["partial_bucket"] is (left != a or right != b)
        counts = point["calculation"]
        check_slice(left, right, counts, point["statistics"])
        assert point["status"] == (
            "ok" if counts["coverage"] == "complete" else "partial"
        )

    cache = quality["cache"]
    assert cache["intervals_complete"] and cache["interval_count"] == len(
        cache["intervals"]
    )
    if hit:
        assert quality["cache_hit"] and cache["fetched_intervals"] == 0
    else:
        assert not quality["cache_hit"] and cache["status"] == "bypassed"
    cursor = start
    for part in cache["intervals"]:
        assert part["start"] == cursor.isoformat()
        stop = datetime.fromisoformat(part["end"])
        check_slice(cursor, stop, part)
        if hit:
            assert part["stored"] and part["reused"]
            assert part["source_query_id"] in result["provenance"]["source_query_ids"]
        else:
            assert not part["stored"] and not part["reused"]
        cursor = stop
    assert cursor == end
