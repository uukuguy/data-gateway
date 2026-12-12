"""Coverage requires per-source evidence even if another source is complete."""

import pytest

from scripts.capstone_plant_coverage import compare_sources


def summary(key, valid):
    return dict(
        source_id=key,
        sample_records=5,
        non_null_records=valid,
        coverage=dict(
            expected_points=5,
            unique_observed_points=5,
            valid_points=valid,
            null_points=5 - valid,
            complete=valid == 5,
            cross_source_filling_performed=False,
            missing_points=0,
            duplicate_records=0,
            conflicting_points=0,
            off_grid_points=0,
        ),
    )


def test_zero_null_and_absent_are_distinct():
    data = dict(sources=[], missing_tables=[], scan_complete=True)
    assert compare_sources(data, {}) == []
    data["sources"] = [summary("a", 5), summary("b", 0)]
    assert compare_sources(data, {"a": [0] * 5, "b": [None] * 5}) == [0, 5]
    with pytest.raises(AssertionError):
        compare_sources(data, {"a": [None] * 5, "b": [0] * 5})


@pytest.mark.parametrize(
    "field",
    [
        "missing_points",
        "duplicate_records",
        "conflicting_points",
        "off_grid_points",
        "cross_source_filling_performed",
        "null_points",
        "complete",
    ],
)
def test_false_coverage_claims_fail(field):
    row = summary("a", 0)
    row["coverage"][field] = True
    with pytest.raises(AssertionError):
        compare_sources(
            dict(sources=[row], missing_tables=[], scan_complete=True),
            {"a": [None] * 5},
        )


@pytest.mark.parametrize(
    "sources,missing,complete",
    [
        ([], ["missing"], True),
        ([], [], False),
        ([summary("a", 5)], [], True),
        ([summary("a", 5)] * 2, [], True),
    ],
)
def test_unverified_empty_result(sources, missing, complete):
    with pytest.raises(ValueError):
        compare_sources(
            dict(sources=sources, missing_tables=missing, scan_complete=complete), {}
        )
