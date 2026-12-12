"""Paired source counts must preserve precision and missingness."""

import pytest

from scripts.capstone_source_pairs import compare_year


def row(key, *values, stamp="2024-01-01 00:00:00"):
    return (key, stamp, *values, *([None] * (60 - len(values))))


def test_paired_values_preserve_decimal_precision_and_missing_categories():
    a = row("a", "-0.0", "1.00", "9007199254740992", None, 0)
    b = row("b", 0, 1, "9007199254740993", 2, None, stamp="2024-01-01 00:00:00.000000")
    only = row("a", 0, stamp="2024-12-31 23:00:00")
    report, examples = compare_year([b, a, only], 2024, ("a", "b"))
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
    report, examples = compare_year([], 2025, ("a", "b"))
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
    report, examples = compare_year(rows, 2024, ("a", "b"))
    assert report["different"] == report["both_non_null"] == 4
    assert report["difference_counts"] == dict(
        first_zero_only=1, second_zero_only=1, opposite_sign=1, different_same_sign=1
    )
    assert set(examples) == set(report["difference_counts"])
