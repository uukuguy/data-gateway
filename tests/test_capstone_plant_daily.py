"""Synthetic controls for source-specific and paired daily MW means."""

import asyncio
from contextlib import closing
from datetime import datetime
import sqlite3

import pytest

from scripts.capstone_bucket_evidence import ABSENT
from scripts.capstone_plant_daily import (
    HOUR,
    ZONE,
    reason,
    reconcile,
    select_days,
    sql_means,
    verify_empty_day,
)
from scripts.capstone_year_boundary import MINUTE_FIELDS

KEYS = ("a", "b")
REF = dict(object_ref=dict(object_id="plant"), measurement_id="power")


def rows(day, nulls=0):
    for hour in range(24):
        for key in KEYS:
            values = [0 if hour == 0 else 12] * 60
            if key == "a" and hour == 0:
                values[:nulls] = [None] * nulls
            yield (str(datetime(2024, 1, day) + hour * HOUR), key, *values)


def test_controls_require_both_sources_every_hour_and_distinguish_zeros():
    records = (
        list(rows(1))[1:]
        + list(rows(2, 60))
        + list(rows(3))
        + list(rows(4, 3))
        + list(rows(5, 10))
        + list(rows(6, 10))
    )
    cases = select_days(records, KEYS)
    assert cases["complete"][0] == datetime(2024, 1, 3, tzinfo=ZONE)
    assert cases["partial"][0] == datetime(2024, 1, 5, tzinfo=ZONE)
    assert cases["complete"][1]["a"][:60] == [0] * 60
    assert cases["partial"][1]["a"].count(None) == 10
    assert cases["partial"][1]["b"].count(None) == 0


def test_duplicate_cannot_replace_missing_hour():
    records = list(rows(1)) + list(rows(2, 5))
    records[2] = records[0]
    with pytest.raises(AssertionError):
        select_days(records, KEYS)


def test_sql_matches_only_common_positions_and_excludes_other_plants():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute(
            f"CREATE TABLE t_abc(ID, MEAS_TYPE, CREATE_TIME, DATASOURCE_ID, {','.join(MINUTE_FIELDS)})"
        )
        data = list(rows(1, 30))
        data[1] = (*data[1][:2], *([9] * 30), *([None] * 15), *([3] * 15))
        for plant in ("plant", "other"):
            db.executemany(
                f"INSERT INTO t_abc VALUES ({','.join('?' * 64)})",
                [(plant, "power", *row) for row in data + list(rows(2))],
            )
        a, b = sql_means(db, "t_abc", REF, KEYS, datetime(2024, 1, 1, tzinfo=ZONE))
    assert a == pytest.approx((1410, 1380 * 12 / 1410, 1395, 1380 * 12 / 1395))
    assert b == pytest.approx(
        (1425, (1380 * 12 + 315) / 1425, 1395, (1380 * 12 + 45) / 1395)
    )


def comparison(*, daily=None, paired=None, count=1410):
    values = [None] * 30 + ["0"] * 30 + ["12"] * 1380
    peer = ["1"] * 60 + [None] * 10 + ["1"] * 1370
    hours = [dict(count=30, mean=0)] + [dict(count=60, mean=12)] * 23
    expected = 1380 * 12 / 1410
    return reconcile(
        values,
        peer,
        hours,
        dict(count=count, mean=daily if daily is not None else expected),
        (1410, expected, 1400, paired if paired is not None else 1370 * 12 / 1400),
    )


def test_weighting_and_common_support_are_separate():
    summary = comparison()
    assert summary["weighted_hourly_matches_daily"] and summary["equal_hourly_differs"]
    assert summary["paired_mean_differs"] and summary["excluded_valid_minutes"] == 10
    assert summary["null_minutes"] == 30


@pytest.mark.parametrize(
    "change", [dict(daily=11.5), dict(count=1440), dict(paired=1380 * 12 / 1410)]
)
def test_wrong_denominator_or_support_is_rejected(change):
    with pytest.raises(AssertionError):
        comparison(**change)


def test_equal_minutes_agree_even_when_hourly_values_differ():
    values = [str(i // 60) for i in range(1440)]
    hours = [dict(mean=i, count=60) for i in range(24)]
    day = dict(count=1440, mean=11.5)
    sql = (1440, 11.5, 1440, 11.5)
    result = reconcile(values, values, hours, day, sql)
    assert not result["equal_hourly_differs"] and not result["paired_mean_differs"]
    hours[0]["mean"] = 10
    with pytest.raises(AssertionError):
        reconcile(values, values, hours, day, sql)


def test_excluding_minutes_can_leave_mean_unchanged():
    values = ["0"] * 1440
    peer = [None] * 30 + ["2"] * 1410
    result = reconcile(
        values,
        peer,
        [dict(count=60, mean=0)] * 24,
        dict(count=1440, mean=0),
        (1440, 0, 1410, 0),
    )
    assert result["excluded_valid_minutes"] == 30
    assert not result["paired_mean_differs"]


def test_missing_hour_does_not_shift_remaining_points_or_become_null():
    records = list(rows(1)) + list(rows(2, 5)) + list(rows(4, 60)) + list(rows(5))[2:]
    selected = select_days(records, KEYS)
    start, samples = selected["missing_hours"]
    assert start.day == 5
    assert samples["a"][:60] == [ABSENT] * 60
    assert samples["a"][60:] == [12] * 1380
    assert selected["null_hour"][1]["a"][:60] == [None] * 60
    assert selected["empty_day"][0].day == 3
    assert all(
        values == [ABSENT] * 1440 for values in selected["empty_day"][1].values()
    )


def test_trailing_day_is_selected_only_inside_annual_partition():
    records = list(rows(1)) + list(rows(2, 5))
    assert select_days(records, KEYS)["empty_day"][0].day == 3
    last = [(stamp.replace("01-02", "12-31"), *row) for stamp, *row in rows(2, 5)]
    before = [(stamp.replace("01-01", "12-30"), *row) for stamp, *row in rows(1)]
    assert "empty_day" not in select_days(before + last, KEYS)


@pytest.mark.parametrize(
    "marker, gap", [(ABSENT, "no_records"), (None, "no_valid_samples")]
)
def test_empty_hour_has_no_mean_or_weight(marker, gap):
    points = [marker] * 60 + [12] * 1380
    hours = [dict(count=0, mean=None)] + [dict(count=60, mean=12)] * 23
    day = dict(count=1380, mean=12)
    sql = (1380, 12, 1380, 12)
    assert reason(points[:60]) == gap and reason(points) == "insufficient_coverage"
    result = reconcile(points, [0] * 1440, hours, day, sql)
    assert result["contributing_hours"] == 23
    assert result["unobserved_minutes"] == (60 if marker is ABSENT else 0)
    assert result["null_minutes"] == (60 if marker is None else 0)
    assert result["paired_minutes"] == 1380 and not result["equal_hourly_differs"]
    hours[0]["mean"] = 0
    with pytest.raises(AssertionError):
        reconcile(points, points, hours, day, sql)


@pytest.mark.parametrize(
    "fault", [None, "zero_mean", "null_as_absent", "not_scanned", "missing_partition"]
)
def test_empty_day_requires_complete_scan_and_no_value(fault):
    calls = []

    async def gateway(tool, **args):
        if tool == "discover_metric_sources":
            return dict(
                scan_complete=fault != "not_scanned",
                sources=[],
                missing_tables=["missing"] if fault == "missing_partition" else [],
            )
        assert tool == "query_object_series" and args["unavailable"] == "no_records"
        daily = "statistics" in args
        calls.append((args["source_id"], daily))
        result = dict(
            status="unavailable",
            data={"mean": 0} if daily and fault == "zero_mean" else None,
            calculation=dict(
                expected_points=1440,
                unobserved_points=1440,
                valid_points=0,
                invalid_points=int(fault == "null_as_absent"),
                received_points=0,
            ),
        )
        return dict(data=[dict(result=result)]) if daily else result

    run = verify_empty_day(gateway, REF, KEYS, datetime(2024, 1, 1, tzinfo=ZONE))
    if fault:
        with pytest.raises(AssertionError):
            asyncio.run(run)
    else:
        assert not asyncio.run(run)["mean_available"]
        assert calls == [(k, daily) for k in KEYS for daily in (False, True)]


def test_sql_one_hour_of_zeros_differs_from_a_wholly_absent_day():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute(
            f"CREATE TABLE t_abc(ID,MEAS_TYPE,CREATE_TIME,DATASOURCE_ID,{','.join(MINUTE_FIELDS)})"
        )
        db.executemany(
            f"INSERT INTO t_abc VALUES ({','.join('?' * 64)})",
            [("plant", "power", *row) for row in list(rows(1))[:2]],
        )
        first = datetime(2024, 1, 1, tzinfo=ZONE)
        assert (
            sql_means(db, "t_abc", REF, KEYS, first, expected_positions=60)
            == ((60, 0, 60, 0),) * 2
        )
        with pytest.raises(AssertionError):
            sql_means(db, "t_abc", REF, KEYS, first, expected_positions=0)
        assert (
            sql_means(db, "t_abc", REF, KEYS, first + 24 * HOUR, expected_positions=0)
            == ((0, None, 0, None),) * 2
        )


@pytest.mark.parametrize("wrong_counts", [False, True])
def test_all_missing_mixed_slice_requires_separate_position_checks(wrong_counts):
    from scripts.capstone_plant_daily import read_minutes

    start = datetime(2024, 2, 1, tzinfo=ZONE)
    values = [None] * 60 + [ABSENT] * 120 + [None] * 60
    seen = []

    async def gateway(tool, start_time, end_time, unavailable, **kwargs):
        a = datetime.fromisoformat(start_time)
        b = datetime.fromisoformat(end_time)
        size = int((b - a).total_seconds() / 60)
        seen.append((a.hour, size, unavailable))
        missing = size if unavailable == "no_records" else 0
        if wrong_counts:
            missing = size - missing
        return dict(
            provenance=dict(source_id="a"),
            calculation=dict(
                expected_points=size,
                received_points=size - missing,
                invalid_points=size - missing,
                missing_points=size,
                unobserved_points=missing,
                valid_points=0,
                off_grid_points=0,
                duplicate_records=0,
            ),
            data=None,
        )

    job = read_minutes(gateway, REF, "a", start, values, "MW")
    if wrong_counts:
        with pytest.raises(AssertionError):
            asyncio.run(job)
    else:
        assert asyncio.run(job) == values
        assert seen == [
            (0, 60, "no_valid_samples"),
            (1, 120, "no_records"),
            (3, 60, "no_valid_samples"),
        ]
