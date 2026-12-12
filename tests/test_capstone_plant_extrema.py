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


def test_extreme_runs_preserve_clock_gaps_and_earliest_longest():
    values = [0, 0, ABSENT, 0, 0, None, 0, 1, 0]
    run = extrema.extreme_run(values, min)
    assert (run.start, run.minutes) == (0, 6)
    assert run.summary() == dict(
        runs=4, single_minute_runs=2, longest_minutes=2, longest_ties=2
    )
    assert extrema.extreme_run([ABSENT] * 59 + [0, 0, 1], min).longest == 2


def test_extreme_runs_do_not_merge_decimal_values_rounded_to_same_float():
    values = [Decimal(2**53), Decimal(2**53 + 1), Decimal(2**53)]
    assert extrema.extreme_run(values, min).count == 2
    assert extrema.extreme_run(values, max).minutes == 1


@pytest.mark.parametrize("length", [1, 239, 240, 480])
def test_longest_run_keeps_missing_neighbor_in_mixed_request(length):
    values = [Decimal(0)] * length + [ABSENT]
    calls = []

    async def query(tool, *, start_time, end_time, partial, **args):
        from datetime import datetime

        left = datetime.fromisoformat(start_time)
        right = datetime.fromisoformat(end_time)
        a, b = (x - BOUNDARY for x in (left, right))
        a, b = a // MINUTE, b // MINUTE
        assert a == sum(calls) and 0 < b - a <= 240 and a < length
        calls.append(b - a)
        missing = int(b > length)
        assert partial == ("insufficient_coverage" if missing else None)
        points = [
            dict(**point(i, 0), valid=True, source_id="a", source_value="0")
            for i in range(a, min(b, length))
        ]
        return dict(
            provenance=dict(source_id="a"),
            calculation=dict(
                expected_points=b - a,
                received_points=len(points),
                missing_points=missing,
                unobserved_points=missing,
                invalid_points=0,
                valid_points=len(points),
                duplicate_records=0,
                off_grid_points=0,
            ),
            data=dict(points=points, unit="MW"),
        )

    report = asyncio.run(
        extrema.verify_stretches(
            query, {}, "a", BOUNDARY, values, "MW", extrema.extreme_run(values, min)
        )
    )
    assert sum(calls) == length + 1 and report["neighbors_checked"] == 1
    assert report["touches_window_edge"] and report["longest_minutes"] == length


def test_extreme_run_summary_matches_independent_clock_grouping():
    from itertools import groupby, product

    for values in product((ABSENT, None, 0, 1), repeat=6):
        valid = [v for v in values if v is not ABSENT and v is not None]
        if not valid:
            continue
        for op in (min, max):
            target = op(valid)
            spans = [
                list(group)
                for hit, group in groupby(
                    range(len(values)), key=lambda i: values[i] == target
                )
                if hit
            ]
            sizes = list(map(len, spans))
            longest = max(sizes)
            run = extrema.extreme_run(values, op)
            assert run.start == spans[sizes.index(longest)][0]
            assert run.minutes == sum(sizes)
            assert run.summary() == dict(
                runs=len(sizes),
                single_minute_runs=sizes.count(1),
                longest_minutes=longest,
                longest_ties=sizes.count(longest),
            )


def test_tied_extrema_distinguish_boundaries_and_mixed_interruptions():
    values = [0, 0, None, ABSENT, 1, 0, ABSENT, 0, 0]
    detail = extrema.describe_stretches(values, 0)
    assert detail["stretches"] == [
        dict(minutes=2, before="window_edge", after="null"),
        dict(minutes=1, before="different", after="missing_row"),
        dict(minutes=2, before="missing_row", after="window_edge"),
    ]
    assert detail["interruptions"] == [
        dict(different=1, null=1, missing_row=1),
        dict(different=0, null=0, missing_row=1),
    ]


def test_equal_float_values_are_distinct_at_decimal_boundary():
    low, high = Decimal(2**53), Decimal(2**53 + 1)
    detail = extrema.describe_stretches([low, high, low], low)
    assert detail["interruptions"] == [dict(different=1, null=0, missing_row=0)]
    assert detail["stretches"][1]["before"] == "different"


@pytest.mark.parametrize("fault", [None, "shorter_run", "gap_kind", "last_neighbor"])
def test_all_stretches_check_more_than_the_longest(monkeypatch, fault):
    values = [9, 8, 0, ABSENT, 0, 0, None, 7]

    async def read(gateway, ref, key, start, samples, unit):
        assert start == BOUNDARY + MINUTE and samples == values[1:-1]
        raw = list(samples)
        if fault == "shorter_run":
            raw[1] = 1
        elif fault == "gap_kind":
            raw[2] = None
        elif fault == "last_neighbor":
            raw[-1] = 3
        return raw

    monkeypatch.setattr(extrema, "read_minutes", read)
    job = extrema.verify_stretches(
        None, {}, "a", BOUNDARY, values, "MW", extrema.extreme_run(values, min)
    )
    if fault:
        with pytest.raises(AssertionError):
            asyncio.run(job)
    else:
        result = asyncio.run(job)
        assert result["verified_window_minutes"] == 6
        assert result["interruptions"] == [dict(null=0, different=0, missing_row=1)]
        assert [s["minutes"] for s in result["stretches"]] == [1, 2]
