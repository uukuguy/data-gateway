"""Paired source counts must preserve precision and missingness."""

import pytest

from scripts.capstone_source_pairs import compare_year


def row(key, *values, stamp="2024-01-01 00:00:00"):
    return (key, stamp, *values, *([None] * (60 - len(values))))


def test_paired_values_preserve_decimal_precision_and_missing_categories():
    a = row("a", "-0.0", "1.00", "9007199254740992", None, 0)
    b = row("b", 0, 1, "9007199254740993", 2, None, stamp="2024-01-01 00:00:00.000000")
    only = row("a", 0, stamp="2024-12-31 23:00:00")
    report, examples, _ = compare_year([b, a, only], 2024, ("a", "b"))
    assert report == dict(
        calendar_minutes=527040,
        both_rows_missing=526920,
        one_row_missing=60,
        both_null=55,
        first_null=1,
        second_null=1,
        both_non_null=3,
        equal_zero=1,
        equal_nonzero=1,
        different=1,
        difference_counts=dict(
            first_zero_only=0,
            second_zero_only=0,
            opposite_sign=0,
            different_same_sign=1,
        ),
    )
    assert examples["equal_zero"][1] == 0
    assert examples["equal_nonzero"][1] == 1
    assert examples["different_same_sign"][1:] == (
        2,
        ("9007199254740992", "9007199254740993"),
    )


def test_empty_common_year_does_not_create_null_minutes():
    report, examples, _ = compare_year([], 2025, ("a", "b"))
    assert not examples and report["both_rows_missing"] == 525600
    assert report["both_null"] == report["both_non_null"] == 0


@pytest.mark.parametrize(
    "rows",
    [
        [row("a"), row("a", stamp="2024-01-01 00:00:00.000000")],
        [row("a"), row("c")],
        [row("a", stamp="2024-01-01 01:00:00"), row("a")],
        [row("a", stamp="2023-12-31 23:00:00")],
        [row("a", stamp="2024-01-01 00:01:00")],
        [row("a")[:-1]],
    ],
)
def test_reject_ambiguous_timeline(rows):
    with pytest.raises(AssertionError):
        compare_year(rows, 2024, ("a", "b"))


@pytest.mark.parametrize("value", ["NaN", "-Infinity", "not numeric"])
def test_invalid_values_are_not_counted_as_disagreements(value):
    with pytest.raises(ValueError):
        compare_year([row("a", value), row("b", 1)], 2024, ("a", "b"))


def test_unequal_zeros_and_signs_are_mutually_exclusive():
    rows = [row("a", "-0", 1, "-3", "-2"), row("b", 1, 0, 3, "-5")]
    report, examples, _ = compare_year(rows, 2024, ("a", "b"))
    assert report["different"] == report["both_non_null"] == 4
    assert report["difference_counts"] == dict(
        first_zero_only=1, second_zero_only=1, opposite_sign=1, different_same_sign=1
    )
    assert set(examples) == set(report["difference_counts"])


def test_runs_cross_hours_but_break_on_null_missing_and_changed_category():
    rows = []
    for hour in (0, 1, 2, 4, 5, 6):
        stamp = f"2024-01-01 {hour:02d}:00:00"
        a, b = [1] * 60, [0] * 60
        if hour == 1:
            a[0] = None
            a[2], b[2] = 0, 1
        rows.append(row("a", *a, stamp=stamp))
        if hour != 5:
            rows.append(row("b", *b, stamp=stamp))
    report, _, runs = compare_year(rows, 2024, ("a", "b"))
    run = runs["second_zero_only"]
    assert run.summary() == dict(
        runs=5, single_minute_runs=1, longest_minutes=117, longest_ties=1
    )
    assert run.start == 63
    assert run.minutes == report["difference_counts"]["second_zero_only"] == 298
    assert runs["first_zero_only"].start == 62
    assert runs["opposite_sign"].start is None


def test_run_counts_match_independent_grouping_for_all_short_patterns():
    from itertools import groupby, product
    from scripts.capstone_source_pairs import Runs

    for pattern in product((False, True), repeat=9):
        run = Runs()
        for position, selected in enumerate(pattern):
            if selected:
                run.add(position)
        lengths = [len(list(group)) for selected, group in groupby(pattern) if selected]
        longest = max(lengths, default=0)
        assert run.summary() == dict(
            runs=len(lengths),
            single_minute_runs=lengths.count(1),
            longest_minutes=longest,
            longest_ties=lengths.count(longest),
        )
        if lengths:
            assert run.start == next(
                i
                for i in range(len(pattern))
                if sum(pattern[i : i + longest]) == longest
            )


@pytest.mark.parametrize(
    "defect",
    [
        None,
        "first",
        "last",
        "before",
        "after",
        "seam",
        "shifted",
        "duplicate",
        "same_category",
    ],
)
def test_raw_run_verification_is_half_open_and_rejects_internal_breaks(defect):
    import asyncio
    from datetime import datetime, timedelta
    from scripts.capstone_source_pairs import Runs, verify_run

    run = Runs()
    for i in range(1, 122):
        run.add(i)
    origin = datetime.fromisoformat("2024-01-01T00:00:00+08:00")
    minute = timedelta(minutes=1)
    requests = []

    async def gateway(tool, *, source_id, start_time, end_time, **kwargs):
        assert tool == "query_object_series" and kwargs["return_packet"]
        start = (datetime.fromisoformat(start_time) - origin) // minute
        end = (datetime.fromisoformat(end_time) - origin) // minute
        requests.append((source_id, start, end))
        points = []
        for i in range(start, end):
            selected = 1 <= i < 122
            if i == dict(first=1, last=121, before=0, after=122, seam=60).get(defect):
                selected = not selected
            value = 0 if source_id == "b" and selected else 1
            if defect == "same_category" and source_id == "a" and i == 60:
                value = 2
            stamp = origin + (i + int(defect == "shifted")) * minute
            points.append(
                dict(
                    time=stamp.isoformat(),
                    source_id=source_id,
                    source_value=str(value),
                    value=value,
                    valid=True,
                )
            )
        return dict(
            provenance=dict(source_id=source_id),
            data=dict(unit="MW", points=points),
            calculation=dict(
                expected_points=end - start,
                received_points=end - start,
                valid_points=end - start,
                off_grid_points=0,
                duplicate_records=int(defect == "duplicate"),
            ),
        )

    def read(key, start, size):
        offset = (start - origin) // minute
        return [
            0 if key == "b" and 1 <= i < 122 else 1
            for i in range(offset, offset + size)
        ]

    task = verify_run(gateway, {}, ("a", "b"), 2024, "second_zero_only", run, read)
    if defect:
        with pytest.raises(AssertionError):
            asyncio.run(task)
    else:
        assert asyncio.run(task) == dict(
            verified_run_minutes=121, verified_neighbor_minutes=2
        )
        assert requests == [
            (key, a, b)
            for a, b in [(0, 60), (60, 120), (120, 123)]
            for key in ("a", "b")
        ]


def test_read_window_clips_hours_without_borrowing_from_other_sources():
    import sqlite3
    from datetime import datetime
    from scripts.capstone_source_pairs import read_window
    from scripts.capstone_year_boundary import MINUTE_FIELDS

    db = sqlite3.connect(":memory:")
    try:
        db.execute(
            f"CREATE TABLE readings(ID,MEAS_TYPE,DATASOURCE_ID,CREATE_TIME,{','.join(MINUTE_FIELDS)})"
        )
        for key in ("a", "b"):
            for h in (0, 1):
                stamp = f"2024-01-01 0{h}:00:00.000000"
                db.execute(
                    f"INSERT INTO readings VALUES({','.join(['?'] * 64)})",
                    ("site", "m", key, stamp, *range(h * 60, h * 60 + 60)),
                )
        args = (
            db,
            "readings",
            "site",
            "m",
            "a",
            datetime.fromisoformat("2024-01-01T00:59:00+08:00"),
        )
        assert read_window(*args, 60) == list(range(59, 119))
        db.execute(
            "DELETE FROM readings WHERE DATASOURCE_ID='a' AND CREATE_TIME>'2024-01-01 00:30:00'"
        )
        assert read_window(*args, 1) == [59]
        with pytest.raises(AssertionError):
            read_window(*args, 2)
    finally:
        db.close()
