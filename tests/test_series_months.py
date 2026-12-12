import asyncio

import pytest

from scripts import benchmark_series_agent as series
from scripts.series_fixture import call, run
from data_gateway.series_months import month_window


def make_months(tmp_path, monkeypatch, seed=17):
    build, calls, profiles, _, _ = series.setup(tmp_path, monkeypatch, "july", seed)
    args = dict(
        power_series_id=profiles[0]["id"],
        reported_series_id=profiles[1]["id"],
        baseline_month="2025-07",
        target_month="2026-07",
        period_hours=12,
    )
    return build, calls, profiles, args


def test_month_plan_single_budget_retained_result(tmp_path, monkeypatch):
    build, calls, _, args = make_months(tmp_path, monkeypatch)
    server = build()

    async def scenario():
        packet = await call(server, "prepare_monthly_comparison", **args)
        assert packet["status"] == "ok", packet
        d = packet["data"]
        assert not calls and d["budget"]["expected_points"] == 1519
        assert d["budget"]["planned_reads"] == 15 and d["baseline_shards"] == 5
        ref = d["plan_ref"]
        first = await run(server, ref)
        assert first["data"]["remaining_shards"] == 7 and len(calls) == 8
        packet = await run(server, ref)
        assert packet["status"] == "ok", packet
        assert len(calls) == 15 and all(
            c[-2][:7] in ("2025-07", "2026-07") for c in calls
        )
        assert all(c[-2][:7] == "2026-07" for c in calls if c[0] == "report")
        replay = await run(server, ref, "replay")
        assert (
            replay["provenance"]["analysis"]["result_sha256"]
            == packet["provenance"]["analysis"]["result_sha256"]
        )
        assert len(calls) == 15
        summary = packet["data"]["monthly_summary"]
        assert summary["baseline"]["month"] == "2025-07"
        assert summary["baseline"]["converted_energy_MWh"] == str(117 * 744)
        assert "reported_energy_MWh" not in summary["baseline"]
        assert summary["target"]["reported_energy_MWh"] == str(137 * 744 + 31)
        assert summary["target"]["converted_minus_reported_MWh"] == "-31"
        assert summary["target_minus_baseline_by_time"][1]["mean_increase"] == "30"
        expected = series.cases(17)["july"][1]
        record = dict(
            case="july",
            answer=dict(
                decision="answer", values=expected, reason="后半日", evidence=[1]
            ),
            calls=[dict(turn=1, reply=packet)],
        )
        assert series.score(record, expected)["passed"]
        packet["data"]["daily_period_change"]["periods"][0]["target_count"] -= 1
        assert not series.score(record, expected)["passed"]

    asyncio.run(scenario())


def test_month_input_limits(tmp_path, monkeypatch):
    build, calls, _, args = make_months(tmp_path, monkeypatch)
    server = build()

    async def scenario():
        for update in [
            dict(period_hours=7),
            dict(baseline_month="2026-07"),
            dict(target_month="2026-13"),
            dict(power_series_id="invalid"),
            dict(expected_catalog_revision="stale"),
        ]:
            packet = await call(
                server, "prepare_monthly_comparison", **{**args, **update}
            )
            assert packet["status"] == "error" and not calls

    asyncio.run(scenario())
    assert month_window("2024-02")[1].startswith("2024-03-01")
    assert month_window("2025-12")[1].startswith("2026-01-01")


def test_missing_baseline_blocks_period_change_but_preserves_target(
    tmp_path, monkeypatch
):
    from scripts import series_fixture

    build, calls, _, args = make_months(tmp_path, monkeypatch)
    power = series_fixture.power

    async def missing(object_id, start_time, end_time):
        result = await power(object_id, start_time, end_time)
        if start_time.startswith("2025-07-01"):
            result["data"]["points"].pop()
        return result

    monkeypatch.setattr(series_fixture, "power", missing)
    server = build()

    async def scenario():
        packet = await call(server, "prepare_monthly_comparison", **args)
        result = await run(server, packet["data"]["plan_ref"], max_shards=16)
        assert result["status"] == "partial"
        data = result["data"]
        assert data["baseline"]["series"][0]["valid"] == 743
        assert data["monthly_summary"]["baseline"]["converted_energy_MWh"] is None
        assert not data["monthly_summary"]["target_minus_baseline_by_time"]
        assert not data["daily_period_change"]["periods"]
        assert not data["daily_period_change"]["largest_increase"]
        assert data["comparison"]["difference"] == "-31"

    asyncio.run(scenario())


def test_grant_rechecked_before_month_resume(tmp_path, monkeypatch):
    from data_gateway.provider_access import ProviderGrant, access_scope

    build, calls, _, args = make_months(tmp_path, monkeypatch)
    server = build()

    async def scenario():
        packet = await call(server, "prepare_monthly_comparison", **args)
        ref = packet["data"]["plan_ref"]
        await run(server, ref, max_shards=1)
        with access_scope(ProviderGrant(frozenset({"grid"}))):
            blocked = await call(server, "prepare_monthly_comparison", **args)
            assert blocked["status"] == "error" and args[
                "reported_series_id"
            ] not in str(blocked)
            assert (await run(server, ref))["status"] == "error"
            only = {**args, "reported_series_id": None}
            prepared = await call(server, "prepare_monthly_comparison", **only)
            assert prepared["data"]["budget"]["planned_reads"] == 10
        assert len(calls) == 1

    asyncio.run(scenario())


@pytest.mark.parametrize("increase", [0, -1, 3])
def test_different_lengths_leap_year_and_tied_periods(tmp_path, monkeypatch, increase):
    from scripts.series_fixture import synthetic_gateway

    build, calls, profiles, options = synthetic_gateway(tmp_path, monkeypatch)
    profiles[0].update(
        valid_from="2024-02-01T00:00:00+08:00",
        valid_to="2024-04-01T00:00:00+08:00",
        seconds=43200,
        chunk_seconds=43200,
    )

    def read(left, right):
        value = 10 + (increase if left.startswith("2024-03") else 0)
        return dict(
            status="ok", data=dict(unit="MW", points=[dict(time=left, value=value)])
        )

    options["power"] = read
    server = build()

    async def scenario():
        packet = await call(
            server,
            "prepare_monthly_comparison",
            power_series_id="load",
            baseline_month="2024-02",
            target_month="2024-03",
            period_hours=12,
        )
        assert packet["data"]["budget"]["planned_reads"] == 120
        for _ in range(4):
            result = await run(server, packet["data"]["plan_ref"], max_shards=32)
        assert result["status"] == "ok" and len(calls) == 120
        data = result["data"]
        assert "comparison" not in data
        assert data["baseline"]["series"][0]["covered_total"] == str(29 * 24 * 10)
        assert data["series"][0]["covered_total"] == str(31 * 24 * (10 + increase))
        change = data["daily_period_change"]
        assert len(change["largest_increase"]) == (2 if increase > 0 else 0)
        for p in change["periods"]:
            assert (p["baseline_count"], p["target_count"], p["difference"]) == (
                29,
                31,
                str(increase),
            )

    asyncio.run(scenario())


def test_month_alternate_periods_computed_without_more_reads(tmp_path, monkeypatch):
    build, calls, _, args = make_months(tmp_path, monkeypatch)
    server = build()

    async def scenario():
        packet = await call(
            server, "prepare_monthly_comparison", **{**args, "period_hours": 24}
        )
        data = (await run(server, packet["data"]["plan_ref"], max_shards=15))["data"]
        change = data["daily_period_change"]
        assert change["periods"][0]["difference"] == "20"
        assert [entry["period_hours"] for entry in change["additional_periods"]] == [
            12,
            6,
        ]
        assert series.monthly_period_evidence(data, series.cases(17)["july"][1])
        assert len(calls) == 15

    asyncio.run(scenario())


def test_capstone_retained_evidence_audit(tmp_path, monkeypatch):
    from copy import deepcopy

    from scripts.check_capstone_months import audit_inputs

    build, reads, _, args = make_months(tmp_path, monkeypatch)
    server = build()

    async def scenario():
        plan = await call(server, "prepare_monthly_comparison", **args)
        ref = plan["data"]["plan_ref"]
        await run(server, ref)
        final = await run(server, ref)
        pages = {}

        async def fetch(name, **params):
            assert name == "read_series_evidence" and params["plan_ref"] == ref
            key = params["shard"], params["offset"]
            if key not in pages:
                pages[key] = await call(server, name, **params)
            return deepcopy(pages[key])

        async def audit(reader, result):
            return await audit_inputs(
                reader, ref, result, args["power_series_id"], args["reported_series_id"]
            )

        result = await audit(fetch, final)
        assert result["pages"] == 23 and result["periods_checked"] == 6
        assert result["converted_minus_reported_MWh"] == "-31"

        async def wrong_value(name, **params):
            reply = await fetch(name, **params)
            if params["offset"] == 100:
                reply["data"]["rows"][0][1] += 1
            return reply

        async def stuck_cursor(name, **params):
            reply = await fetch(name, **params)
            reply["data"]["next_offset"] = 0
            return reply

        for reader in (wrong_value, stuck_cursor):
            with pytest.raises(AssertionError):
                await audit(reader, final)
        wrong_sign = deepcopy(final)
        wrong_sign["data"]["monthly_summary"]["target"]["converted_minus_reported_MWh"] = "31"
        with pytest.raises(AssertionError):
            await audit(fetch, wrong_sign)
        assert len(reads) == 15

    asyncio.run(scenario())


def test_same_reader_loses_paused_plan_when_provider_scope_changes(tmp_path, monkeypatch):
    from data_gateway.provider_access import ProviderGrant, access_scope

    build, reads, _, args = make_months(tmp_path, monkeypatch)
    server = build()
    full = ProviderGrant(frozenset({"grid", "audit"}))
    restricted = ProviderGrant(frozenset({"grid"}))

    async def scenario():
        with access_scope(full, principal="reader"):
            plan = await call(server, "prepare_monthly_comparison", **args)
            ref = plan["data"]["plan_ref"]
            part = await run(server, ref, max_shards=1)
            assert part["data"]["remaining_shards"] == 14
            assert len(reads) == 1
        with access_scope(restricted, principal="reader"):
            for action in ("status", "advance", "background", "retry", "replay", "cancel"):
                denied = await run(server, ref, action)
                assert denied["status"] == "error"
                assert denied["gaps"][0]["reason"] == "analysis_reference_unavailable"
            evidence = await call(server, "read_series_evidence", plan_ref=ref, shard=0)
            assert evidence["gaps"][0]["reason"] == "analysis_reference_unavailable"
            assert len(reads) == 1
            # An approved power-only plan must not reuse the broader grant's cached input.
            narrow = await call(
                server, "prepare_monthly_comparison", **{**args, "reported_series_id": None}
            )
            await run(server, narrow["data"]["plan_ref"], max_shards=1)
            assert len(reads) == 2 and reads[0] == reads[1]
        with access_scope(full, principal="reader"):
            original = await run(server, ref, "status")
            assert original["data"]["task"]["state"] == "paused"
            assert original["data"]["remaining_shards"] == 14
            assert len(reads) == 2

    asyncio.run(scenario())
