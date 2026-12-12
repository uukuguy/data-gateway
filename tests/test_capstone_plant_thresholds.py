"""Strict threshold controls at Beijing midnight, including unobserved days."""

from datetime import datetime
from decimal import Decimal

import pytest

from scripts.capstone_bucket_evidence import ABSENT
from scripts.capstone_plant_thresholds import check_threshold, observed_boundaries


def stats(count, hits, days):
    return dict(count=count, above_count=hits, above_days=days)


def fixture():
    # UTC 15:58 is 23:58 in Beijing. Skip a whole date after the second day.
    start = datetime.fromisoformat("2024-02-28T15:58:00+00:00")
    values = [1, 2, 0, 0, 0, None, 4] + [ABSENT] * (2880 - 5) + [-1]
    data = dict(
        summary=stats(7, 3, 2),
        points=[
            dict(start_time=f"{date}T00:00:00+08:00", statistics=day)
            for date, day in zip(
                ("2024-02-28", "2024-02-29", "2024-03-01", "2024-03-02"),
                (stats(2, 2, 1), stats(4, 1, 1), stats(0, 0, 0), stats(1, 0, 0)),
                strict=True,
            )
        ],
    )
    return data, start, values


def test_midnight_and_distinct_dates_exclude_equal_null_absent():
    data, start, values = fixture()
    assert observed_boundaries(values) == (0, 4)
    assert check_threshold(data, start, values, 0) == dict(
        equal_minutes=3,
        above_count=3,
        above_days=2,
        daily_above_minutes=[2, 1, None, 0],
        decimal_above_count=3,
        decimal_above_days=2,
        daily_decimal_counts_match=True,
    )


@pytest.mark.parametrize(
    "index,field,value",
    [
        (None, "above_count", 6),
        (None, "above_days", 3),
        (None, "above_days", 1),
        (0, "above_days", 2),
        (1, "above_count", 4),
        (2, "above_count", 1),
        (3, "above_days", True),
        (3, "above_count", False),
    ],
)
def test_reject_bad_period_or_bucket(index, field, value):
    data, start, values = fixture()
    row = data["summary"] if index is None else data["points"][index]["statistics"]
    row[field] = value
    with pytest.raises(AssertionError):
        check_threshold(data, start, values, 0)


def test_decimal_rounding_can_hide_a_whole_date():
    values = [Decimal("1"), Decimal("1.00000000000000001")]
    boundary, maximum = observed_boundaries(values)
    assert boundary != maximum and float(boundary) == float(maximum)
    start = datetime.fromisoformat("2024-01-01T00:00:00+08:00")
    data = dict(
        summary=stats(2, 0, 0),
        points=[dict(start_time=start.isoformat(), statistics=stats(2, 0, 0))],
    )
    report = check_threshold(data, start, values, boundary)
    assert report["equal_minutes"] == 2
    assert report["above_count"] == report["above_days"] == 0
    assert report["decimal_above_count"] == report["decimal_above_days"] == 1
    assert not report["daily_decimal_counts_match"]


def test_empty_window_has_no_test_boundary():
    with pytest.raises(AssertionError):
        observed_boundaries([None, ABSENT])
