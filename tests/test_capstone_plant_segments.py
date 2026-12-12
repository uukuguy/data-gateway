"""Don't accept a plausible total from incompatible clipped day receipts."""

import pytest

from scripts.capstone_bucket_evidence import ABSENT
from scripts.capstone_plant_segments import reconcile, split_offset


def test_choose_right_inclusive_hit_only_when_same_date_has_two():
    assert split_offset([None, 0, 2, ABSENT, 2], 0) == 4
    assert split_offset([ABSENT] * 1439 + [2, 2], 0) is None
    assert split_offset([0] * 1440 + [1, 2, 3], 1) == 1442


def entry(request, left, right, count):
    origin = dict(
        source_id="a",
        source_revision="r",
        database_mapping="p",
        source_object_id="o",
        source_measurement_id="m",
        request_id=request,
    )
    point = dict(
        start_time="2024-02-29T00:00:00+08:00",
        window_start=left,
        window_end=right,
        statistics=dict(count=count, above_count=count),
    )
    data = dict(
        unit="MW",
        data_ref="series",
        points=[point],
        summary=dict(above_count=count, above_days=1),
    )
    return dict(
        query=dict(start_time=left, end_time=right, threshold=0),
        result=dict(provenance=origin, calculation=dict(threshold=0), data=data),
    )


def receipts():
    start, middle, end = [f"2024-02-29T00:0{i}:00+08:00" for i in range(3)]
    return entry("full", start, end, 2), [
        entry("a", start, middle, 1),
        entry("b", middle, end, 1),
    ]


def test_split_hits_once_per_date():
    assert reconcile(*receipts()) == dict(
        segments=2,
        summed_above_days=2,
        distinct_above_days=1,
        daily_counts_verified=True,
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("provenance.source_id", "b"),
        ("provenance.source_revision", "next"),
        ("provenance.database_mapping", "other"),
        ("provenance.source_object_id", "other"),
        ("provenance.source_measurement_id", "other"),
        ("provenance.request_id", "a"),
        ("data.unit", "kW"),
        ("data.data_ref", "other"),
        ("calculation.threshold", 1),
        ("query.threshold", 1),
        ("statistics.above_count", 0),
        ("statistics.count", 2),
        ("point.start_time", "2024-03-01T00:00:00+08:00"),
        ("point.window_start", "2024-02-29T00:00:00+08:00"),
    ],
)
def test_refuse_incompatible_segments(field, value):
    whole, parts = receipts()
    second = parts[1]
    point = second["result"]["data"]["points"][0]
    refs = dict(
        **second["result"],
        query=second["query"],
        point=point,
        statistics=point["statistics"],
    )
    section, key = field.split(".")
    refs[section][key] = value
    with pytest.raises(AssertionError):
        reconcile(whole, parts)


@pytest.mark.parametrize("time", ["00:00:30", "00:01:30"])
def test_reject_overlap_or_gap_even_if_counts_match(time):
    whole, parts = receipts()
    second = parts[1]
    left = f"2024-02-29T{time}+08:00"
    second["query"]["start_time"] = left
    second["result"]["data"]["points"][0]["window_start"] = left
    with pytest.raises(AssertionError):
        reconcile(whole, parts)
