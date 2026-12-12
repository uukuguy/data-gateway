"""Guard exact ties and field-batch joins for observed plant extrema."""

import asyncio
from decimal import Decimal

import pytest

from scripts import capstone_plant_extrema as extrema
from scripts.capstone_bucket_evidence import ABSENT, MINUTE
from scripts.capstone_year_boundary import BOUNDARY, MINUTE_FIELDS


def point(offset, value):
    return dict(time=(BOUNDARY + offset * MINUTE).isoformat(), value=value)


def test_earliest_tie_skips_missing_and_null_but_keeps_zero():
    values = [ABSENT, None, Decimal("-0.1"), 0, Decimal("-0.10"), 0]
    summary = dict(count=4, min=point(2, -0.1), max=point(3, 0))
    assert extrema.locate(values, BOUNDARY, summary) == (
        dict(min_occurrences=2, max_occurrences=2),
        [2, 3, 4, 5],
    )
    summary["min"] = point(4, -0.1)
    with pytest.raises(AssertionError):
        extrema.locate(values, BOUNDARY, summary)


def test_single_observation_needs_one_read():
    summary = dict(count=1, min=point(1, 0), max=point(1, 0))
    assert extrema.locate([None, 0], BOUNDARY, summary)[1] == [1]


def test_float_tie_does_not_certify_exact_peak():
    values = [Decimal(2**53), Decimal(2**53 + 1)]
    assert float(values[0]) == float(values[1])
    same = point(0, float(values[0]))
    with pytest.raises(AssertionError):
        extrema.locate(values, BOUNDARY, dict(count=2, min=same, max=same))


@pytest.mark.parametrize(
    "fault", [None, "missing", "duplicate", "shift", "swap", "null"]
)
def test_native_projection_join(monkeypatch, fault):
    samples = {k: [v] * 60 + [ABSENT] * 4260 for k, v in (("a", 0), ("b", None))}
    rows = [
        {
            "t.DATASOURCE_ID": k,
            "t.CREATE_TIME": str(BOUNDARY.replace(tzinfo=None)),
            **{"t." + f: values[i] for i, f in enumerate(MINUTE_FIELDS)},
        }
        for k, values in samples.items()
    ]

    async def execute(call, request, *, require_index):
        assert require_index
        if "t.V00" in request["columns"]:
            return rows
        a, b = rows
        if fault == "missing":
            return [a]
        if fault == "duplicate":
            return [a, b, a]
        if fault == "shift":
            a["t.CREATE_TIME"] = "2025-01-01 00:01:00"
        if fault == "swap":
            a["t.DATASOURCE_ID"], b["t.DATASOURCE_ID"] = "b", "a"
        if fault == "null":
            a["t.V59"] = None
        return [b, a]

    monkeypatch.setattr(extrema, "execute", execute)
    ref = dict(object_ref=dict(object_id="site"), measurement_id="P")
    job = extrema.native_minutes(None, "table", ref, BOUNDARY, samples)
    if fault:
        with pytest.raises(AssertionError):
            asyncio.run(job)
    else:
        assert asyncio.run(job) == samples
