from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from data_gateway.cache import ResultCache
from data_gateway.monthly_cache import MonthlySamples

BOUNDARY = datetime.fromisoformat("2025-06-01T00:00:00+08:00")


def stamp(minutes):
    return BOUNDARY + timedelta(minutes=minutes)


@pytest.fixture(params=["memory", "sqlite"])
def sample(request, tmp_path):
    cache = ResultCache(
        tmp_path / "cache.sqlite" if request.param == "sqlite" else None
    )

    def run(name, left, right, *, empty=False, mode="use", entries=10):
        def fetch(start, end, timeout):
            yield [] if empty else [dict(time=start.isoformat(), value=1, valid=True)]

        limits = SimpleNamespace(
            cache_entries=entries, cache_ttl_seconds=600, cache_max_bytes=1000000
        )
        query = MonthlySamples(
            cache,
            limits,
            {"series": "fixture"},
            stamp(left),
            stamp(right),
            mode,
            name,
            fetch,
            10,
        )
        list(query.batches())
        return query

    return run


def test_cross_month_oldest_request_and_clipped_evidence(sample):
    seed = sample("seed", 0, 5)
    extended = sample("extend", -3, 7)
    assert extended.source_ids == ["seed", "extend"]
    assert extended.oldest == seed.oldest
    assert extended.metadata()["status"] == "partial_hit"
    assert extended.fetched == 2
    assert extended.metadata()["intervals_complete"]
    assert [
        (item["start"], item["end"], item["source_query_id"], item["reused"])
        for item in extended.metadata()["intervals"]
    ] == [
        (stamp(a).isoformat(), stamp(b).isoformat(), name, hit)
        for a, b, name, hit in [
            (-3, 0, "extend", False),
            (0, 5, "seed", True),
            (5, 7, "extend", False),
        ]
    ]
    clipped = sample("subset", -1, 2)
    assert clipped.hit
    intervals = clipped.metadata()["intervals"]
    assert len(intervals) == 2
    assert intervals[0]["start"] == stamp(-1).isoformat()
    assert intervals[-1]["end"] == stamp(2).isoformat()
    assert all(i["reused"] for i in intervals)


def test_empty_extension_does_not_claim_full_retention(sample):
    sample("seed", 0, 2)
    for name in ("extend", "retry"):
        query = sample(name, 0, 4, empty=True)
        meta = query.metadata()
        assert meta["status"] == "partial_hit"
        assert not meta["months"][0]["stored"]
        assert meta["ttl_seconds"] == 0 and meta["expires_at"] is None
        assert meta["fetched_intervals"] == 1
        assert [part["stored"] for part in meta["intervals"]] == [True, False]
    assert sample("seed-only", 0, 2).hit


def test_unrelated_cached_interval_does_not_make_empty_query_stored(sample):
    sample("seed", 0, 2)
    query = sample("empty", 4, 5, empty=True)
    assert not query.months[0]["stored"]
    assert query.reused == 0 and query.fetched == 1


def test_bypass_and_refresh_preserve_actual_origin(sample):
    sample("seed", 0, 5)
    bypass = sample("bypass", 0, 5, mode="bypass")
    assert not bypass.metadata()["intervals"][0]["stored"]
    assert sample("warm", 0, 5).source_ids == ["seed"]
    refreshed = sample("replace", 0, 5, mode="refresh")
    assert not refreshed.metadata()["intervals"][0]["reused"]
    assert sample("warm-again", 0, 5).source_ids == ["replace"]


def test_fragmented_input_marks_truncation_without_losing_counts(sample, monkeypatch):
    monkeypatch.setattr("data_gateway.monthly_cache.MAX_INTERVAL_DETAILS", 2)
    sample("middle", 1, 2)
    meta = sample("extend", 0, 3).metadata()
    assert meta["interval_count"] == 3
    assert not meta["intervals_complete"]
    assert len(meta["intervals"]) == 2
    assert meta["fetched_intervals"] == 2


@pytest.mark.parametrize("persistent", [False, True])
def test_interval_quality_counts_clipped_nulls_absences_and_off_grid(
    tmp_path, persistent
):
    cache = ResultCache(tmp_path / "samples.db" if persistent else None)
    limits = SimpleNamespace(
        cache_entries=10, cache_ttl_seconds=600, cache_max_bytes=1000000
    )
    fetches = []

    def fetch(start, end, timeout):
        fetches.append((start, end))
        yield [
            dict(time=stamp(i).isoformat(), valid=value is not None, value=value)
            for i, value in [(-3, 3), (-2, None), (-1.5, 2), (0, 0), (1, None), (3, 3)]
            if start <= stamp(i) < end
        ]

    def run(left, right, name):
        query = MonthlySamples(
            cache,
            limits,
            {"series": "fixture"},
            stamp(left),
            stamp(right),
            "use",
            name,
            fetch,
            10,
            step_minutes=1,
        )
        list(query.batches())
        return query.metadata()

    run(0, 4, "seed")
    extended = run(-3, 3, "extend")
    assert extended["status"] == "partial_hit"
    assert [row["source_query_id"] for row in extended["intervals"]] == [
        "extend",
        "seed",
    ]
    fields = (
        "expected_points",
        "received_points",
        "valid_points",
        "invalid_points",
        "off_grid_points",
        "unobserved_points",
    )

    def counts(meta):
        return [tuple(row[k] for k in fields) for row in meta["intervals"]]

    assert counts(extended) == [(3, 3, 2, 1, 1, 1), (3, 2, 1, 1, 0, 1)]
    clipped = run(-1, 2, "clipped")
    assert clipped["hit"] and all(row["reused"] for row in clipped["intervals"])
    assert counts(clipped) == [(1, 0, 0, 0, 0, 1), (2, 2, 1, 1, 0, 0)]
    assert fetches == [(stamp(0), stamp(4)), (stamp(-3), stamp(0))]
