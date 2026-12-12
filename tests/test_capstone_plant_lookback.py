"""Keep extra observations outside the original extrema window."""

from decimal import Decimal

import pytest

from scripts.capstone_bucket_evidence import ABSENT
from scripts.capstone_plant_lookback import continuation, paired


@pytest.mark.parametrize(
    "prior, extra, boundary",
    [
        ([1, 0, 0], 2, "different"),
        ([0, None, 0], 1, "null"),
        ([0, ABSENT, 0], 1, "missing_row"),
        ([0, 0, 0], 3, "lookback_limit"),
        ([0, 0, -1], 0, "different"),
    ],
)
def test_only_immediately_adjacent_original_value_extends_run(prior, extra, boundary):
    assert continuation(prior, [0, 0, ABSENT, 0]) == dict(
        in_window_minutes=2,
        preceding_equal_minutes=extra,
        observed_run_minutes=2 + extra,
        preceding_boundary=boundary,
    )


def test_do_not_merge_nearby_decimal_or_reselect_minimum():
    low, high = Decimal(2**53), Decimal(2**53 + 1)
    assert float(low) == float(high)
    assert continuation([low, high], [high, high])["preceding_equal_minutes"] == 1
    with pytest.raises(AssertionError):
        continuation([1], [1, 0])


def test_paired_coverage_preserves_direction_null_and_decimal_disagreement():
    assert paired([0, None, ABSENT, 1, 1], [0, 2, ABSENT, None, 2]) == {
        "valid_valid": 2,
        "null_valid": 1,
        "missing_row_missing_row": 1,
        "valid_null": 1,
        "equal_valid_minutes": 1,
    }
    with pytest.raises(ValueError):
        paired([0, 0], [0])


@pytest.mark.parametrize("fault", ["other_source", "previous_minute", "gap", "resume"])
def test_inconsistent_recheck_is_not_accepted(monkeypatch, fault):
    import asyncio
    from datetime import datetime

    from scripts import capstone_plant_lookback as lookback
    from scripts.capstone_plant_daily import ZONE

    start = datetime(2024, 3, 1, tzinfo=ZONE)
    previous = {k: [0] * 1440 for k in ("a", "b")}
    streams = {
        "a": [0] * 60 + [ABSENT] * 60 + [0] * 60,
        "b": [1] * 60 + [ABSENT] * 60 + [2] * 60,
    }

    async def read(gateway, ref, key, left, samples, unit):
        values = list(samples)
        if key == "b" and left == start and fault == "other_source":
            return streams["a"]
        if key == "a":
            if left < start and fault == "previous_minute":
                values[-1] = 3
            if left == start and fault == "gap":
                values[65] = None
            if left == start and fault == "resume":
                values[120] = 1
        return values

    monkeypatch.setattr(lookback, "read_minutes", read)
    with pytest.raises(AssertionError):
        asyncio.run(
            lookback.verify_lookback(None, {}, start, streams, previous, "a", "MW")
        )
