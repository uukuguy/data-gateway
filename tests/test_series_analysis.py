from data_gateway.series_analysis import Series, calculate, plan_windows
import pytest

START = "2026-07-01T00:00:00+08:00"
MID = "2026-07-01T00:30:00+08:00"
END = "2026-07-01T01:00:00+08:00"


def profile(**changes):
    base = dict(
        id="load",
        provider="grid",
        tool="power",
        object_id="A",
        canonical_id="region-a",
        metric="用电",
        scope="net",
        direction="in",
        revision="r1",
        unit="MW",
        sampling="interval_mean",
        seconds=1800,
        approved=True,
        evidence="fixture/v1",
        arguments={"object_id": "A"},
        valid_from=START,
        valid_to=END,
    )
    return Series(**{**base, **changes})


def page(rows, **changes):
    return {"status": "ok", "rows": rows, **changes}


def compare(inputs, reported=112, left=None, **flags):
    profiles = [
        left or profile(),
        profile(
            id="reported",
            tool="report",
            unit="MWh",
            sampling="interval_total",
            seconds=3600,
        ),
    ]
    return calculate(
        profiles,
        START,
        END,
        "energy",
        3600,
        [[page(inputs, **flags)], [page([[START, reported]])]],
    )


def test_recompute_complete_partial_instant():
    rows = [[START, 100], [MID, 120]]
    data = compare(rows)
    assert data["series"][0]["covered_total"] == "110"
    assert data["comparison"]["difference"] == "-2"
    assert data["comparison"]["percentage"] == "-1.785714"
    assert not data["series"][0]["quality"]["source_snapshot_verified"]
    partial = compare(rows[:1])
    assert partial["series"][0]["covered_total"] == "50"
    assert partial["series"][0]["missing"] == [[MID, END]]
    assert partial["comparison"]["difference"] is None
    instant = compare(rows, left=profile(sampling="instant"))
    assert instant["series"][0]["covered_total"] is None
    assert instant["comparison"]["difference"] is None
    assert compare(rows, 0)["comparison"]["percentage"] is None


@pytest.mark.parametrize(
    "left",
    [
        {"approved": False},
        {"unit": "unknown"},
        {"direction": "out"},
        {"scope": "gross"},
        {"canonical_id": "unrelated"},
        {"canonical_id": None},
    ],
)
def test_noncomparable_basis(left):
    assert (
        compare([[START, 100], [MID, 120]], left=profile(**left))["comparison"][
            "difference"
        ]
        is None
    )


def test_duplicate_and_invalid_slots_do_not_contribute():
    data = compare([[START, 100], [START, 110], [MID, 0], [END, 8]])
    assert data["comparison"]["difference"] is None
    assert data["series"][0]["covered_total"] == "0"
    assert data["series"][0]["duplicates"] == 1
    assert data["series"][0]["invalid"] == 1
    assert data["series"][0]["missing"] == [[START, MID]]
    assert compare([[START, True], [MID, "NaN"]])["series"][0]["valid"] == 0


def test_source_warning_and_unit_conflict():
    rows = [[START, 100], [MID, 120]]
    assert compare(rows, status="partial")["comparison"]["difference"] is None
    assert compare(rows, unit="kW")["series"][0]["covered_total"] is None
    assert (
        compare(rows, left=profile(unit="kW"))["series"][0]["covered_total"] == "0.11"
    )


def test_time_alignment_and_buckets():
    assert plan_windows(profile(chunk_seconds=1800), START, END) == [
        [START, MID],
        [MID, END],
    ]
    with pytest.raises(ValueError):
        plan_windows(profile(), START, "2026-07-01T00:44:00+08:00")
    d = calculate(
        [profile()],
        START,
        END,
        "summary",
        1800,
        [[page([[START, -10], ["2026-06-30T16:30:00Z", 20]])]],
    )
    assert [b["mean"] for b in d["series"][0]["groups"]] == ["-10", "20"]


@pytest.mark.parametrize(
    "rows",
    [[[START, 1], [START, 2]], [[MID, False], [START, 2]], [[START, 1], [END, 2]]],
)
def test_cache_rejects_bad_samples(rows):
    from data_gateway.series_analysis import cacheable_samples

    assert not cacheable_samples(profile(), page(rows, window=[START, END]))


def test_peak_comparison_marks_first_tie_and_rejects_incomplete_day():
    from datetime import datetime, timedelta

    start = datetime.fromisoformat(START)
    end = (start + timedelta(days=1)).isoformat()
    stamps = [(start + timedelta(hours=i)).isoformat() for i in range(24)]
    left = profile(seconds=3600, valid_to=end)
    right = profile(seconds=3600, valid_to=end, provider="audit", tool="other")
    inputs = [
        [page([[t, 110 if i in (10, 15) else 90] for i, t in enumerate(stamps)])],
        [page([[t, 105 if i == 9 else 80] for i, t in enumerate(stamps)])],
    ]

    def peak():
        return calculate([left, right], START, end, "peak", 86400, inputs)

    packet = peak()
    assert packet["series"][0]["peak_time"] == stamps[10]
    assert packet["comparison"]["difference"] == "5"
    assert packet["comparison"]["field"] == "max"
    inputs[0][0]["rows"].pop()
    assert peak()["comparison"]["difference"] is None


@pytest.mark.parametrize(("unit", "power"), [("MW", 1), ("kW", 1000), ("GW", "0.001")])
def test_energy_converts_after_summing_intervals(unit, power):
    rows = [
        [f"2026-07-01T00:{minute}:00+08:00", power] for minute in ("00", "20", "40")
    ]
    result = compare(rows, reported=1, left=profile(seconds=1200, unit=unit))
    assert result["series"][0]["covered_total"] == "1"
    assert result["comparison"]["difference"] == "0"
    assert result["comparison"]["groups"][0]["difference"] == "0"


def test_replay_is_independent_of_callers_decimal_context():
    from decimal import Inexact, localcontext

    rows = [[START, 100], [MID, 120]]
    reference = compare(rows)
    with localcontext() as context:
        context.traps[Inexact] = True
        assert compare(rows) == reference


def test_v1_replay_preserves_original_rounding_and_rejects_unknown_formula():
    rows = [[f"2026-07-01T00:{minute}:00+08:00", 1] for minute in ("00", "20", "40")]
    args = ([profile(seconds=1200)], START, END, "energy", 3600, [[page(rows)]])
    legacy = calculate(*args, formula="gateway-series/1")
    assert legacy["series"][0]["covered_total"] == "0." + "9" * 96
    assert calculate(*args)["series"][0]["covered_total"] == "1"
    with pytest.raises(ValueError, match="formula_unsupported"):
        calculate(*args, formula="gateway-series/99")
