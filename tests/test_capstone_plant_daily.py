"""Synthetic controls for source-specific and paired daily MW means."""

from contextlib import closing
from datetime import datetime
import sqlite3

import pytest

from scripts.capstone_plant_daily import HOUR, ZONE, reconcile, select_days, sql_means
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
