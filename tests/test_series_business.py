"""Offline business scenarios through registered MCP tools and two synthetic sources."""

import asyncio
from datetime import datetime, timedelta

import pytest

from test_series_tools import START, call, fixture as fixture, plan, run

DAY_END = "2026-07-02T00:00:00+08:00"


def configure(fixture, left, right, *, seconds=1800, unit="MW"):
    build, calls, profiles, options = fixture
    for index, (key, values) in enumerate((("power", left), ("report", right))):
        step = 86400 // len(values)
        assert step % seconds == 0
        profile = profiles[index]
        profile.update(
            valid_to=DAY_END,
            seconds=step,
            chunk_seconds=86400,
            unit=unit,
            sampling="interval_mean",
            cache_seconds=0,
        )
        rows = []
        for n, value in enumerate(values):
            stamp = (
                datetime.fromisoformat(START) + timedelta(seconds=step * n)
            ).isoformat()
            if value is not None:
                rows.append(
                    {
                        profile["time_field"]: stamp,
                        profile["value_field"]: value,
                        "id": profile["object_id"],
                    }
                )

        def respond(start, end, rows=rows, profile=profile):
            assert (start, end) == (START, DAY_END)
            return {
                "status": "ok",
                "data": {"unit": profile["unit"], profile["rows_field"]: rows},
            }

        options[key] = respond
    return build, calls, profiles


async def execute(server, operation):
    ref = await plan(server, end_time=DAY_END, operation=operation, group_seconds=3600)
    return ref, await run(server, ref)


def test_q01_full_day_localizes_hour_and_retains_contributing_cells(fixture):
    reported = [110] * 24
    reported[13] = 112
    build, calls, profiles = configure(fixture, [100, 120] * 24, reported)
    profiles[1].update(sampling="interval_total", unit="MWh")
    server = build()

    async def scenario():
        ref, result = await execute(server, "energy")
        assert result["status"] == "ok"
        comparison = result["data"]["comparison"]
        assert comparison["difference"] == "-2"
        assert [
            i for i, g in enumerate(comparison["groups"]) if g["difference"] != "0"
        ] == [13]
        for shard, offset, expected in [(0, 26, [100, 120]), (1, 13, [112])]:
            evidence = await call(
                server,
                "read_series_evidence",
                plan_ref=ref,
                shard=shard,
                offset=offset,
                limit=len(expected),
            )
            rows = evidence["data"]["rows"]
            assert rows[0][0] == comparison["groups"][13]["start"]
            assert [r[1] for r in rows] == expected
        replay = await run(build(), ref, "replay")
        assert (
            replay["provenance"]["analysis"]["result_sha256"]
            == result["provenance"]["analysis"]["result_sha256"]
        )
        assert len(calls) == 2

    asyncio.run(scenario())


@pytest.mark.parametrize("missing", [False, True])
def test_q03_peak_tie_and_missing_window(fixture, missing):
    values = [115 if i in (10, 16) else 80 for i in range(24)]
    if missing:
        values[12] = None
    build, _, _ = configure(fixture, values, [100] * 24)
    _, packet = asyncio.run(execute(build(), "peak"))
    observed = packet["data"]["series"][0]
    assert observed["peak_time"] == "2026-07-01T10:00:00+08:00"
    assert packet["data"]["comparison"]["difference"] == (None if missing else "15")
    assert packet["status"] == ("partial" if missing else "ok")


@pytest.mark.parametrize("case", ["S02", "S03", "S06"])
def test_semantic_stop_preserves_source_evidence(fixture, case):
    build, calls, profiles = configure(
        fixture,
        [400] * 24 if case == "S03" else [-10, 20] * 12,
        [None] * 24 if case == "S03" else [10] * 24,
    )
    a, b = profiles
    if case == "S02":
        a.update(metric="电厂有功", direction="signed", unit="unknown")
        b.update(metric="电厂有功", direction="out")
        blocker = "direction"
    elif case == "S03":
        a.update(metric="静态水位上限", unit="m", sampling="unknown")
        b.update(metric="动态水位", unit="m", sampling="instant")
        blocker = "sampling"
    else:
        a.update(metric="13052001", scope="generator", approved=False)
        b.update(metric="13052001", scope="grid")
        blocker = "scope"
    server = build()

    async def scenario():
        discovery = await call(server, "discover_series_sources", query="region-a")
        assert blocker in discovery["data"]["conflicts"] and not calls
        ref, packet = await execute(server, "summary")
        assert packet["status"] == "partial"
        comparison = packet["data"]["comparison"]
        assert blocker in comparison["blockers"] and comparison["difference"] is None
        if case == "S02":
            page = await call(
                server, "read_series_evidence", plan_ref=ref, shard=0, limit=2
            )
            assert [r[1] for r in page["data"]["rows"]] == [-10, 20]
        if case == "S03":
            assert packet["data"]["series"][1]["valid"] == 0
        assert len(calls) == 2

    asyncio.run(scenario())
