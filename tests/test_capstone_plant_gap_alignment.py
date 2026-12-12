"""Changing cut points must never move a sample or turn NULL into a missing row."""

import asyncio
from datetime import datetime

import pytest

from grid_database.domain.metric_alignment import align_points
from scripts.capstone_bucket_evidence import ABSENT, MINUTE
from scripts.capstone_plant_daily import ZONE, reason
from scripts.capstone_plant_gap_alignment import common_ranges, verify_gap_alignment


@pytest.mark.parametrize("indices", [[1, 1], [3, 1], [1, 2, 2]])
def test_duplicate_or_reversed_positions_are_rejected(indices):
    with pytest.raises(AssertionError):
        common_ranges(indices)


@pytest.mark.parametrize(
    "fault", [None, "shift", "wrong_kind", "revision", "swapped", "same_count"]
)
def test_two_splits_compare_positions_and_per_source_quality(fault):
    start = datetime(2025, 1, 1, 23, 0, tzinfo=ZONE)
    streams = {
        "a": [0] * 60 + [ABSENT] * 300 + [1] * 60,
        "b": [2] * 59 + [None] + [3] * 300 + [ABSENT] + [2] * 59,
    }
    calls = []

    async def gateway(tool, queries, start_time, end_time, bin_seconds, **kwargs):
        left = (datetime.fromisoformat(start_time) - start) // MINUTE
        right = (datetime.fromisoformat(end_time) - start) // MINUTE
        assert tool == "align_object_metrics" and 0 < right - left <= 240
        calls.append((left, right))
        series = []
        for q in queries:
            values = streams[q["source_id"]][left:right]
            gap = reason(values)
            points = [
                dict(
                    time=(start + (left + i) * MINUTE).isoformat(),
                    value=v,
                    valid=v is not None,
                )
                for i, v in enumerate(values)
                if v is not ABSENT
            ]
            bins = align_points(points, start_time, end_time, bin_seconds, 60)
            status = (
                "ok"
                if not gap
                else "partial"
                if gap == "insufficient_coverage"
                else "unavailable"
            )
            series.append(
                dict(
                    **q,
                    sample_seconds=60,
                    bins=bins,
                    source_status=status,
                    gaps=[dict(reason=gap)] if gap else [],
                    provenance=dict(source_revision="v1"),
                )
            )
        common = [
            i
            for i in range(right - left)
            if all(item["bins"][i]["complete"] for item in series)
        ]
        if left == 0 and right == 60:
            if fault == "shift":
                series[0]["bins"][0]["start_time"] = end_time
            elif fault == "wrong_kind":
                series[1]["bins"][-1].update(invalid_points=0, missing_points=1)
            elif fault == "revision":
                series[1]["provenance"]["source_revision"] = "v2"
            elif fault == "swapped":
                series.reverse()
            elif fault == "same_count":
                common[-1] = 59
        return dict(
            status="partial",
            data=dict(
                series=series,
                source_revision="v1",
                bin_seconds=60,
                interpolation_performed=False,
                cross_source_filling_performed=False,
                common_coverage=dict(
                    total_bins=right - left, complete_bin_indices=common
                ),
            ),
        )

    task = verify_gap_alignment(gateway, dict(revision="v1"), start, streams, "a", 60)
    if fault:
        with pytest.raises(AssertionError):
            asyncio.run(task)
    else:
        result = asyncio.run(task)
        assert calls == [
            (0, 240),
            (240, 420),
            (0, 60),
            (60, 300),
            (300, 360),
            (360, 420),
        ]
        assert result["common_ranges"] == [[0, 59], [361, 420]]
        assert result["common_minutes"] == 118
        assert result["sources"] == [
            dict(valid=120, missing=300, invalid=0),
            dict(valid=418, missing=1, invalid=1),
        ]
        assert result["fixed"]["empty_common"] == 0
        assert result["gap_edges"]["empty_common"] == 2
