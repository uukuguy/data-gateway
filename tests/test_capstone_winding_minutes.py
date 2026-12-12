from datetime import datetime, timedelta

import pytest

from scripts.capstone_bucket_evidence import ABSENT
from scripts.capstone_plant_coverage import minute_profiles
from scripts.capstone_year_boundary import check_raw_points
from scripts.capstone_winding_minutes import calendar_profile


def row(hour, source="s"):
    stamp = datetime(2024, 1, 1) + timedelta(hours=hour)
    return (source, stamp.isoformat(), 0, None, *([1] * 58))


def test_year_edges_are_separate_from_missing_records_and_null_values():
    timeline, profiles = minute_profiles([row(3), row(1)], 2024, expected_sources=1)
    summary = calendar_profile(2024, *timeline["s"], profiles["s"])
    assert summary == dict(
        calendar_hours=8784,
        leading_absent_hours=1,
        internal_absent_hours=1,
        trailing_absent_hours=8780,
        internal_gaps=1,
        absent_minutes=8782 * 60,
        non_null_minutes=118,
        null_minutes=2,
        all_null_hours=0,
        partial_hours=2,
        fully_populated_hours=0,
    )


@pytest.mark.parametrize("other", [row(1), row(1, "extra")])
def test_control_rejects_duplicate_hours_and_split_sources(other):
    with pytest.raises(AssertionError):
        minute_profiles([row(1), other], 2024, expected_sources=1)


def test_no_interior_gaps_does_not_mean_full_year():
    timeline, profiles = minute_profiles([row(0), row(1)], 2024, expected_sources=1)
    summary = calendar_profile(2024, *timeline["s"], profiles["s"])
    assert summary["internal_gaps"] == 0
    assert summary["trailing_absent_hours"] == 8782


@pytest.mark.parametrize("error", ["filled", "shifted", "source", "unit", "zero"])
def test_raw_minutes_keep_timestamp_positions_and_nulls(error):
    start = datetime.fromisoformat("2024-01-01T00:00:00+08:00")
    samples = [0, ABSENT, None]
    points = [
        dict(
            time=start.isoformat(), valid=True, source_value="0", value=0, source_id="s"
        ),
        dict(
            time=(start + timedelta(minutes=2)).isoformat(),
            valid=False,
            source_value=None,
            value=None,
            source_id="s",
        ),
    ]
    data = dict(unit="A", points=points)
    check_raw_points(data, start, "s", samples, "A")
    if error == "filled":
        points.insert(
            1, dict(points[1], time=(start + timedelta(minutes=1)).isoformat())
        )
    elif error == "shifted":
        points[1]["time"] = (start + timedelta(minutes=1)).isoformat()
    elif error == "source":
        points[0]["source_id"] = "other"
    elif error == "unit":
        data["unit"] = "V"
    else:
        points[0]["valid"] = False
    with pytest.raises((AssertionError, ValueError)):
        check_raw_points(data, start, "s", samples, "A")
