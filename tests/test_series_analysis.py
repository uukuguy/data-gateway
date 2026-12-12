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
