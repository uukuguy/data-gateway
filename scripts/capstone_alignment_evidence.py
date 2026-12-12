"""Compare source discovery and independently aligned native minutes with local rows."""

from datetime import datetime, timedelta

from scripts.capstone_bucket_evidence import ABSENT


def compare_sources(data, readings, *, size=5):
    if data["scan_complete"] is not True or data["missing_tables"]:
        raise ValueError("scan incomplete")
    sources = {s["source_id"]: s for s in data["sources"]}
    if len(sources) != len(data["sources"]) or sources.keys() != readings.keys():
        raise ValueError("missing, duplicate or unexpected source")
    counts = []
    for key, values in readings.items():
        source = sources[key]
        assert len(values) == size
        observed = size - values.count(ABSENT)
        valid = observed - values.count(None)
        assert observed == source["sample_records"] > 0
        assert valid == source["non_null_records"]
        cov = source["coverage"]
        assert cov["expected_points"] == size
        assert cov["unique_observed_points"] == observed
        assert cov["missing_points"] == size - observed
        assert cov["valid_points"] == valid and cov["null_points"] == observed - valid
        assert cov["complete"] is (valid == size)
        assert cov["cross_source_filling_performed"] is False
        assert all(
            cov[k] == 0
            for k in (
                "duplicate_records",
                "conflicting_points",
                "off_grid_points",
            )
        )
        counts.append(valid)
    return sorted(counts)


def check_bins(data, queries, samples, reasons, *, size=5, start=None):
    assert data["bin_seconds"] == 60 and not data["cross_source_filling_performed"]
    assert not data["interpolation_performed"]
    common = set(range(size))
    for item, query, values, reason in zip(
        data["series"], queries, samples, reasons, strict=True
    ):
        assert (
            item["metric_ref"] == query["metric_ref"]
            and item["source_id"] == query["source_id"]
        )
        assert item["sample_seconds"] == 60 and len(item["bins"]) == size
        assert values is None or len(values) == size
        if reason:
            assert (
                item["source_status"]
                == ("partial" if reason == "insufficient_coverage" else "unavailable")
                and item["gaps"][0]["reason"] == reason
            )
        else:
            assert item["source_status"] == "ok" and not item["gaps"]
        for index, row in enumerate(item["bins"]):
            if start is not None:
                assert datetime.fromisoformat(row["start_time"]) == start + timedelta(
                    minutes=index
                )
                assert datetime.fromisoformat(row["end_time"]) == start + timedelta(
                    minutes=index + 1
                )
            assert (
                row["duplicate_records"]
                == row["off_grid_points"]
                == row["conflicting_points"]
                == 0
            )
            missing = values is None or values[index] is ABSENT
            invalid = not missing and values[index] is None
            valid = not missing and not invalid
            assert row["expected_points"] == 1 and row["complete"] is valid
            assert (
                row["missing_points"],
                row["invalid_points"],
                row["valid_points"],
            ) == (int(missing), int(invalid), int(valid))
            if not valid:
                common.discard(index)
            expected = float(values[index]) if valid else None
            assert row["mean"] == row["min"] == row["max"] == expected
    coverage = data["common_coverage"]
    assert coverage["total_bins"] == size and coverage[
        "complete_bin_indices"
    ] == sorted(common)
    return len(common)


async def align(gateway, bounds, refs, samples, reasons):
    queries = [dict(metric_ref=ref, source_id=key) for ref, key in refs]
    data = await gateway(
        "align_object_metrics",
        queries=queries,
        bin_seconds=60,
        partial="alignment_incomplete" if any(reasons) else None,
        **bounds,
    )
    start = datetime.fromisoformat(bounds["start_time"])
    size = (datetime.fromisoformat(bounds["end_time"]) - start) // timedelta(minutes=1)
    return check_bins(data, queries, samples, reasons, size=size, start=start)


def merge_indices(packets):
    """Only accept the documented sample gaps in this two-source experiment."""
    if not packets:
        raise ValueError("Alignment body required")
    allowed = {
        "ok": [set()],
        "partial": [{"insufficient_coverage"}],
        "unavailable": [{"no_records"}, {"no_valid_samples"}],
    }
    merged = []
    offset = 0
    for packet in packets:
        data = packet.get("data")
        if packet.get("status") not in ("ok", "partial") or not data:
            raise ValueError("Alignment body required")
        coverage = data["common_coverage"]
        size = coverage["total_bins"]
        if type(size) is not int or size <= 0 or len(data["series"]) != 2:
            raise ValueError("Missing bins or sources")
        common = set(range(size))
        for item in data["series"]:
            reasons = {gap["reason"] for gap in item["gaps"]}
            if reasons not in allowed.get(item["source_status"], []):
                raise ValueError("Source evidence unavailable")
            if len(item["bins"]) != size:
                raise ValueError("Incomplete bin list")
            complete = {i for i, b in enumerate(item["bins"]) if b["complete"]}
            if item["source_status"] == "unavailable" and complete:
                raise ValueError("Unavailable source marked complete")
            common.intersection_update(complete)
        if sorted(common) != coverage["complete_bin_indices"]:
            raise ValueError("Common positions disagree")
        merged.extend(offset + i for i in sorted(common))
        offset += size
    return merged
