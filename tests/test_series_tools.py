import asyncio
import json
import sys

import pytest

from data_gateway.server import create_server
from data_gateway.service import Gateway
from data_gateway.provider_access import ProviderGrant, access_scope
from data_gateway.series_store import SeriesStore
from scripts.series_fixture import (
    START,
    END,
    call,
    plan,
    prepare,
    profile,
    run,
    synthetic_gateway,
)


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    return synthetic_gateway(tmp_path, monkeypatch)


def test_real_mcp_discovery_shards_replay_cache(fixture):
    from mcp.shared.memory import create_connected_server_and_client_session

    build, calls, _, _ = fixture
    server = build()

    async def scenario():
        async with create_connected_server_and_client_session(server) as client:
            visible = {t.name for t in (await client.list_tools()).tools}
            assert {
                "discover_series_sources",
                "prepare_series_plan",
                "run_series_plan",
            } <= visible

            async def mcp(name, **args):
                reply = await client.call_tool(name, args)
                assert reply.structuredContent, reply
                return reply.structuredContent

            found = (await mcp("discover_series_sources", query="region-a", limit=1))[
                "data"
            ]
            assert found["next_offset"] == 1 and found["selection_required"]
            assert (
                "sampling" in found["conflicts"]
                and "arguments" not in found["candidates"][0]
            )
            p = (await mcp("prepare_series_plan", **prepare()))["data"]
            assert not calls and p["budget"]["planned_reads"] == 3
            first = (
                await mcp("run_series_plan", plan_ref=p["plan_ref"], max_shards=1)
            )["data"]
            assert first["task"]["state"] == "paused" and len(calls) == 1
            assert first["remaining_shards"] == 2 and "尚未完成" in first["guidance"]
            page = (await mcp("read_series_evidence", plan_ref=p["plan_ref"], shard=0))[
                "data"
            ]
            assert page["evidence_scope"] == "retained_shard_only"
            assert page["shard_count"] == 1 and page["planned_shards"] == 3
            assert page["plan_state"] == "paused" and len(calls) == 1
            response = await mcp("run_series_plan", plan_ref=p["plan_ref"])
            assert response["status"] == "ok", response
            assert response["data"]["comparison"]["difference"] == "-2"
            evidence = response["provenance"]["analysis"]
            assert len(evidence["shards"]) == 3 and len(calls) == 3
            replay = await mcp(
                "run_series_plan", plan_ref=p["plan_ref"], action="replay"
            )
            assert (
                replay["provenance"]["analysis"]["result_sha256"]
                == evidence["result_sha256"]
            )
            assert len(calls) == 3
        cached = await run(server, await plan(server))
        assert all(s["cache_hit"] for s in cached["provenance"]["analysis"]["shards"])
        assert len(calls) == 3
        await run(server, await plan(server, cache_mode="refresh"))
        assert len(calls) == 6
        await run(server, await plan(server, cache_mode="bypass"))
        assert len(calls) == 9

    asyncio.run(scenario())


def test_grant_scope_and_rebinding(fixture):
    build, calls, profiles, _ = fixture
    server = build()

    async def scenario():
        with access_scope(ProviderGrant(frozenset({"grid"}))):
            visible = await call(server, "discover_series_sources")
            assert visible["data"]["total"] == 1 and "audit" not in str(visible)
            assert (await call(server, "prepare_series_plan", **prepare()))[
                "status"
            ] == "error"
        grant = ProviderGrant(frozenset({"grid", "audit"}))
        with access_scope(grant, principal="A"):
            ref = await plan(server)
        with access_scope(grant, principal="B"):
            assert (await run(server, ref))["status"] == "error"
        profiles[0]["revision"] = "v2"
        with access_scope(grant, principal="A"):
            assert (await run(build(), ref))["gaps"][0][
                "reason"
            ] == "analysis_binding_changed"
        assert not calls

    asyncio.run(scenario())


def test_explicit_retry_and_cancel(fixture):
    build, calls, _, options = fixture
    server = build()

    async def scenario():
        ref = await plan(server)
        options["fail"] = True
        failed = await run(server, ref)
        assert failed["data"]["task"]["recovery"] == "explicit_retry", failed
        background = await run(server, ref, "background")
        assert background["status"] == "partial"
        assert background["gaps"][0]["reason"] == "analysis_outcome_unknown"
        assert background["data"]["task"]["recovery"] == "explicit_retry"
        assert background["data"]["scheduled"] is False
        assert "next_action" not in background["data"]
        options.clear()
        assert (await run(build(), ref))["data"]["task"]["state"] == "interrupted"
        assert len(calls) == 1
        assert (await run(server, ref, "retry"))["status"] == "ok"
        options["slow"] = asyncio.Event()
        ref = await plan(server, cache_mode="bypass")
        active = asyncio.create_task(run(server, ref))
        async with asyncio.timeout(3):
            while len(calls) < 5:
                await asyncio.sleep(0.01)
        assert (await run(server, ref, "status"))["data"]["task"]["state"] == "running"
        assert (await run(server, ref, "cancel"))["data"]["task"][
            "state"
        ] == "cancelled"
        options["slow"].set()
        assert (await active)["data"]["task"]["state"] == "cancelled"
        assert len(calls) == 5

    asyncio.run(scenario())


def test_storage_ttl_capacity_and_integrity(tmp_path):
    now = [0]
    store = SeriesStore(tmp_path, ttl=10, max_jobs=1, clock=lambda: now[0])
    ref = store.create("A", {"test": 1})
    with pytest.raises(ValueError, match="exhausted"):
        store.create("A", {})
    assert store.mark(ref, "running")
    assert store.cached("A", "key", writer=ref) is None
    assert store.append(ref, 0, {"rows": []}, "key", 2, True)
    assert store.cached("A", "key") and not store.cached("B", "key")
    now[0] = 2
    assert not store.cached("A", "key")
    with store.tx() as db:
        db.execute("UPDATE shards SET payload='{}'")
    with pytest.raises(ValueError, match="checksum"):
        store.pages(ref, "A")
    now[0] = 10
    store.create("A", {})
    with pytest.raises(ValueError, match="unavailable"):
        store.load(ref, "A")


def test_background_and_evidence(fixture):
    from data_gateway.progressive_discovery import fingerprint

    build, calls, _, options = fixture
    server = build()

    async def scenario():
        ref = await plan(server)
        options["slow"] = asyncio.Event()
        await run(server, ref, "background", max_shards=1)
        await run(server, ref, "background", max_shards=1)
        async with asyncio.timeout(3):
            while not calls:
                await asyncio.sleep(0.01)
            options["slow"].set()
            while (await run(server, ref, "status"))["data"]["task"][
                "state"
            ] != "succeeded":
                await asyncio.sleep(0.01)
        frozen = (await run(server, ref, "replay"))["provenance"]["analysis"]
        evidence = (await call(server, "read_series_evidence", plan_ref=ref, shard=0))[
            "data"
        ]
        assert evidence["rows"] == [[START, 100]]
        assert fingerprint(evidence["rows"]) == frozen["shards"][0]["input_sha256"]
        assert len(calls) == 3

    asyncio.run(scenario())


def test_background_revocation_does_not_commit_late_input(fixture):
    build, calls, _, options = fixture
    server = build()

    async def scenario():
        allowed = True
        with access_scope(
            ProviderGrant(frozenset({"grid", "audit"})),
            principal="A",
            validate=lambda: allowed,
        ):
            ref = await plan(server)
            options["slow"] = asyncio.Event()
            await run(server, ref, "background")
            async with asyncio.timeout(3):
                while not calls:
                    await asyncio.sleep(0.01)
                allowed = False
                options["slow"].set()
                await asyncio.sleep(0.05)
                assert (await run(server, ref, "status"))["status"] == "error"
                allowed = True
                status = (await run(server, ref, "status"))["data"]
                assert status["reason"] == "analysis_authorization_changed"
                assert status["task"]["recovery"] == "new_task"
                assert status["task"]["terminal"] is True
                state = status["task"]
                assert state["progress"]["completed"] == 0 and state["state"] == "failed"
                retry = await run(server, ref, "retry")
                assert retry["data"]["task"]["state"] == "failed"
                assert len(calls) == 1

    asyncio.run(scenario())


def test_synthetic_sqlite_series_under_real_binding(tmp_path, monkeypatch):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from build_synthetic_suite import build
    from serve_offline import prepare_synthetic_binding

    root = tmp_path / "suite"
    build(root, profile="quick")
    state = root / "state"
    prepare_synthetic_binding(root, root, state_dir=state)
    monkeypatch.setenv("DATA_GATEWAY_STATE_DIR", str(state))
    from data_gateway.server import attach_startup_binding

    gateway = Gateway.from_file(root / "gateway.json")
    # Discover against the same selected generation used by the serving process.
    attach_startup_binding(gateway, state)
    obj = gateway.find_business_objects("grid", object_id="SYN-PROVINCE-0")["data"][
        "objects"
    ][0]["object_ref"]
    metric = gateway.list_object_metrics(obj, measurement_id="LOAD_MW")["data"][
        "metrics"
    ][0]["query_options"][0]["metric_ref"]
    start, end = "2026-07-15T00:00:00+08:00", "2026-07-15T01:00:00+08:00"
    series = profile(
        provider="grid-default",
        tool="query_object_series",
        metric="LOAD_MW",
        object_id=obj["object_id"],
        sampling="instant",
        seconds=60,
        valid_from=start,
        valid_to="2026-07-16T00:00:00+08:00",
        chunk_seconds=1800,
        arguments={"metric_ref": metric, "source_id": "synthetic:baseline"},
    )
    directory = root / "directory.json"
    directory.write_text(
        json.dumps({"schema": "gateway-series/1", "series": [series.model_dump()]})
    )
    monkeypatch.setenv("DATA_GATEWAY_SERIES_CATALOG", str(directory))
    server = create_server(gateway)

    async def scenario():
        ref = await plan(
            server,
            series_ids=["load"],
            start_time=start,
            end_time=end,
            operation="summary",
        )
        packet = await run(server, ref)
        assert packet["status"] == "ok", packet["gaps"]
        assert server.series_store.monitor_state()[0]["completed_shards"] == 2
        assert packet["data"]["series"][0]["valid"] == 60
        page = await call(
            server, "read_series_evidence", plan_ref=ref, shard=1, limit=10
        )
        assert page["data"]["next_offset"] == 10
        assert page["data"]["rows"][0][0] == "2026-07-15T00:30:00+08:00"

        # Independently check the native minute read against the authored 15-minute table.
        import sqlite3
        from contextlib import closing
        from datetime import datetime, timedelta
        from decimal import Decimal, localcontext

        with closing(
            sqlite3.connect((root / "data.sqlite").as_uri() + "?mode=ro", uri=True)
        ) as db:
            quarters = db.execute(
                """SELECT LOAD_MW,TIME FROM SYN_GRID_OPERATION_2026
                WHERE GRID_ID=? AND SCENARIO_ID='baseline' AND TIME>=? AND TIME<?
                ORDER BY TIME""",
                (obj["object_id"], "2026-07-15 00:00:00", "2026-07-16 00:00:00"),
            ).fetchall()
        assert len(quarters) == 96
        value, time = max(quarters, key=lambda row: row[0])
        daily = await plan(
            server,
            series_ids=["load"],
            start_time=start,
            end_time=series.valid_to,
            operation="peak",
            group_seconds=3600,
        )
        first = await run(server, daily, max_shards=24)
        assert first["data"]["task"]["state"] == "paused"
        restarted = create_server(Gateway.from_file(root / "gateway.json"))
        result = await run(restarted, daily, max_shards=24)
        assert result["status"] == "ok", str(result)[:400]
        measured = result["data"]["series"][0]
        assert measured["valid"] == 1440 and len(measured["groups"]) == 24
        with localcontext(prec=96):
            for hour, group in enumerate(measured["groups"]):
                begin = datetime.fromisoformat(start) + timedelta(hours=hour)
                samples = [
                    Decimal(str(v)) for v, _ in quarters[hour * 4 : hour * 4 + 4]
                ]
                assert group["start"] == begin.isoformat()
                assert group["end"] == (begin + timedelta(hours=1)).isoformat()
                assert group["expected"] == group["count"] == 60
                assert Decimal(group["min"]) == min(samples)
                assert Decimal(group["max"]) == max(samples)
                assert Decimal(group["mean"]) == sum(samples) / 4
        assert Decimal(measured["max"]) == Decimal(str(value))
        assert (
            measured["peak_time"] == datetime.fromisoformat(time).isoformat() + "+08:00"
        )
        frozen = await run(server, daily, "replay")
        assert (
            frozen["provenance"]["analysis"]["result_sha256"]
            == result["provenance"]["analysis"]["result_sha256"]
        )

    asyncio.run(scenario())


def test_adapter_filter_object_and_truncation():
    from data_gateway.series_tools import _page

    series = profile(filters={"kind": "power"}, object_field="id")
    packet = {
        "status": "ok",
        "data": {
            "points": [
                {"time": START, "id": "A", "kind": "power", "value": 2},
                {"time": START, "id": "B", "kind": "other", "value": 99},
            ]
        },
    }
    normalized = _page(series, packet, [START, END])
    assert normalized["rows"] == [[START, 2]] and normalized["excluded"] == 1
    packet["data"]["points"][0]["id"] = "B"
    with pytest.raises(ValueError, match="object_changed"):
        _page(series, packet, [START, END])
    packet["data"]["next_offset"] = 2
    with pytest.raises(ValueError, match="truncated"):
        _page(series, packet, [START, END])


def test_reject_changed_directory_and_replay_without_input(fixture):
    build, calls, profiles, _ = fixture

    async def scenario():
        before = build()
        directory = (await call(before, "discover_series_sources"))["data"]
        profiles[1]["scope"] = "gross"
        after = build()
        rejected = await call(
            after,
            "prepare_series_plan",
            **prepare(expected_catalog_revision=directory["catalog_revision"]),
        )
        assert rejected["gaps"][0]["reason"] == "analysis_catalog_changed"
        assert (await run(after, await plan(after), "replay"))["status"] == "error"
        assert calls == []

    asyncio.run(scenario())


def test_large_plan_cold_warm_and_replay(fixture):
    from datetime import datetime, timedelta
    from time import perf_counter

    build, calls, profiles, options = fixture
    end = (datetime.fromisoformat(START) + timedelta(seconds=100000)).isoformat()
    profiles[0].update(seconds=1, chunk_seconds=5000, valid_to=end)
    options["batch"] = 5000
    server = build()

    async def scenario():
        digest = None
        for mode in ("cold", "warm", "replay"):
            before = len(calls)
            start = perf_counter()
            if mode != "replay":
                ref = await plan(
                    server, series_ids=["load"], end_time=end, operation="summary"
                )
            result = await run(
                server, ref, "replay" if mode == "replay" else "advance", max_shards=20
            )
            print(mode, round(perf_counter() - start, 3), len(calls) - before)
            assert result["status"] == "ok", str(result)[:500]
            assert result["data"]["series"][0]["valid"] == 100000
            actual = result["provenance"]["analysis"]["result_sha256"]
            assert digest in (None, actual)
            digest = actual
            assert len(calls) - before == (20 if mode == "cold" else 0)

    asyncio.run(scenario())


def test_short_plan_explicit_execution_and_long_preflight(fixture):
    from datetime import datetime, timedelta

    build, calls, profiles, _ = fixture
    profiles[0]["valid_to"] = (
        datetime.fromisoformat(START) + timedelta(days=1)
    ).isoformat()
    server = build()

    async def scenario():
        short = await call(server, "prepare_series_plan", **prepare(execute_short=True))
        assert short["data"]["comparison"]["difference"] == "-2"
        assert short["data"]["budget"]["planned_reads"] == len(calls) == 3
        assert short["data"]["task"]["state"] == "succeeded"
        long = await call(
            server,
            "prepare_series_plan",
            **prepare(
                series_ids=["load"],
                execute_short=True,
                end_time=profiles[0]["valid_to"],
            ),
        )
        assert long["data"]["source_accessed"] is False
        assert long["data"]["budget"]["planned_reads"] == 48
        assert long["data"]["task"]["state"] == "queued"
        assert len(calls) == 3

    asyncio.run(scenario())


def test_short_budget_stop_returns_recoverable_plan(fixture, monkeypatch):
    from data_gateway import platform_execution as execution

    build, calls, _, _ = fixture
    server = build()
    limit = execution.Limits(children=1)
    monkeypatch.setattr(execution, "Limits", lambda: limit)

    async def scenario():
        packet = await call(
            server, "prepare_series_plan", **prepare(execute_short=True)
        )
        assert packet["status"] == "partial"
        ref = packet["data"]["plan_ref"]
        assert packet["data"]["next_action"]["arguments"] == {
            "plan_ref": ref,
            "action": "status",
        }
        assert len(calls) == 1
        await run(server, ref, "status")
        await run(server, ref, "advance")
        assert len(calls) == 1

    asyncio.run(scenario())


def test_joint_metadata_search_includes_authorized_series(
    fixture, monkeypatch, tmp_path
):
    import sqlite3
    from contextlib import closing

    index = tmp_path / "dictionary.sqlite"
    with closing(sqlite3.connect(index)) as db, db:
        db.execute("CREATE TABLE snapshot(revision TEXT)")
        db.execute("INSERT INTO snapshot VALUES ('r1')")
    monkeypatch.setenv("DATA_GATEWAY_STANDARD_DICTIONARY", str(index))
    build, calls, _, _ = fixture
    server = build()

    async def scenario():
        with access_scope(ProviderGrant(frozenset({"grid"}))):
            response = await call(
                server,
                "resolve_gateway_metadata",
                queries=["region-a", "负荷"],
                include_dictionary=False,
                include_national_catalog=False,
                include_metric_bindings=False,
            )
            assert "sections" in response["data"], response
            section = response["data"]["sections"]["series_sources"]
            assert [row["id"] for row in section["rows"]] == ["load"]
            assert section["matched_queries"] == [["region-a", "负荷"]]
            assert section["receipts"][0]["data"]["catalog_revision"]
            assert not calls

    asyncio.run(scenario())


@pytest.mark.parametrize("refresh_ok", [True, False])
def test_refresh_fences_older_inflight_cache_writers(tmp_path, refresh_ok):
    slow, fresh = SeriesStore(tmp_path), SeriesStore(tmp_path)
    old = slow.create("A", {})
    new = fresh.create("A", {})
    assert slow.mark(old, "running") and fresh.mark(new, "running")
    assert slow.cached("A", "key", writer=old) is None
    assert fresh.cached("A", "key", writer=new, refresh=True) is None
    if refresh_ok:
        assert fresh.append(new, 0, {"value": 2}, "key", 90, True)
    else:
        assert fresh.mark(new, "failed")
    assert slow.append(old, 0, {"value": 1}, "key", 90, True)
    assert slow.page(old, "A", 0) == {"value": 1}
    assert slow.cached("A", "key") == ({"value": 2} if refresh_ok else None)


def test_cancelled_refresh_cannot_invalidate_live_cache(tmp_path):
    store = SeriesStore(tmp_path)
    original = store.create("A", {})
    assert store.mark(original, "running")
    assert store.cached("A", "key", writer=original) is None
    assert store.append(original, 0, {"value": 1}, "key", 90, True)
    cancelled = store.create("A", {})
    assert store.mark(cancelled, "cancelled")
    with pytest.raises(ValueError, match="reference_unavailable"):
        store.cached("A", "key", writer=cancelled, refresh=True)
    assert store.cached("A", "key") == {"value": 1}


def test_upgrade_replays_original_result_and_isolates_cache(fixture, monkeypatch):
    build, calls, profiles, _ = fixture
    profiles[0].update(seconds=1200, chunk_seconds=1200)

    async def scenario():
        with monkeypatch.context() as old:
            old.setattr("data_gateway.series_tools.FORMULA", "gateway-series/1")
            before = build()
            ref = await plan(before)
            original = await run(before, ref)
        # Golden digest from an unmodified 48116cf process with this fixture.
        digest = "2f10f96a23ae39f2f156c33fd8a03b088a66febd5dde21bef380ab0b57084bc7"
        assert original["provenance"]["analysis"]["result_sha256"] == digest
        server = build()
        calls.clear()
        status = (await run(server, ref, "status"))["data"]
        assert status["formula"] == "gateway-series/1"
        assert status["current_formula"] == "gateway-series/2"
        assert "舍入" in status["formula_notice"]
        assert status["next_action"]["arguments"]["action"] == "replay"
        page = await call(server, "read_series_evidence", plan_ref=ref, shard=0)
        assert page["data"]["formula"] == status["formula"]
        assert page["data"]["rows"] == [[START, 100]]
        replay = await run(server, ref, "replay")
        assert replay["provenance"]["analysis"]["result_sha256"] == digest
        assert replay["data"]["formula"] == status["formula"]
        assert not calls
        new = await run(server, await plan(server))
        assert new["data"]["formula"] == status["current_formula"]
        assert len(calls) == 4
        assert not any(s["cache_hit"] for s in new["provenance"]["analysis"]["shards"])
        with access_scope(ProviderGrant(frozenset({"grid"}))):
            assert (await run(server, ref, "replay"))["status"] == "error"
            assert (await call(server, "read_series_evidence", plan_ref=ref, shard=0))[
                "status"
            ] == "error"
        profiles[1]["revision"] = "changed"
        changed = build()
        for packet in (
            await run(changed, ref, "replay"),
            await call(changed, "read_series_evidence", plan_ref=ref, shard=0),
        ):
            assert packet["gaps"][0]["reason"] == "analysis_binding_changed"
        assert len(calls) == 4

    asyncio.run(scenario())


def test_upgrade_replans_only_after_explicit_preflight(fixture, monkeypatch):
    build, calls, _, _ = fixture

    async def scenario():
        with monkeypatch.context() as old:
            old.setattr("data_gateway.series_tools.FORMULA", "gateway-series/1")
            before = build()
            paused = await plan(before, cache_mode="bypass")
            await run(before, paused, max_shards=1)
            unknown = await plan(before)
            before.series_store.mark(unknown, "interrupted", "analysis_outcome_unknown")
        server = build()
        calls.clear()
        for action in ("advance", "retry", "background", "status"):
            result = await run(server, paused, action)
            assert result["gaps"][0]["reason"] == "analysis_replan_required"
            assert result["data"]["task"]["recovery"] == "new_task"
            pending = await run(server, unknown, action)
            assert pending["gaps"][0]["reason"] == "analysis_outcome_unknown"
            assert "next_action" not in pending["data"]
        evidence = await call(server, "read_series_evidence", plan_ref=paused, shard=0)
        assert evidence["data"]["rows"] == [[START, 100]]
        assert (await run(server, paused, "replay"))["status"] == "error"
        next_step = result["data"]["next_action"]
        assert next_step["arguments"]["cache_mode"] == "bypass"
        assert next_step["arguments"]["execute_short"] is False
        preflight = await call(server, next_step["tool"], **next_step["arguments"])
        assert preflight["data"]["plan_ref"] != paused
        assert preflight["data"]["formula"] == "gateway-series/2"
        assert (await run(server, paused, "cancel"))["data"]["task"][
            "state"
        ] == "cancelled"
        assert not calls

    asyncio.run(scenario())


def test_legacy_running_request_requires_abandoned_lease(fixture, monkeypatch):
    build, calls, _, _ = fixture

    async def scenario():
        with monkeypatch.context() as old:
            old.setattr("data_gateway.series_tools.FORMULA", "gateway-series/1")
            before = build()
            ref = await plan(before)
            assert before.series_store.mark(ref, "running")
        server = build()
        with before.series_store.lease(ref) as held:
            assert held
            active = await run(server, ref, "status")
            assert active["data"]["task"]["state"] == "running"
            assert "next_action" not in active["data"]
        orphan = await run(server, ref, "retry")
        assert orphan["data"]["task"]["state"] == "interrupted"
        assert orphan["gaps"][0]["reason"] == "analysis_outcome_unknown"
        assert "next_action" not in orphan["data"]
        assert not calls

    asyncio.run(scenario())


@pytest.mark.parametrize("seq", [0, 1])
def test_missing_shard_blocks_resume_before_duplicate_read(fixture, seq):
    build, calls, _, _ = fixture
    server = build()

    async def scenario():
        ref = await plan(server, cache_mode="bypass")
        await run(server, ref, max_shards=2)
        with server.series_store.tx() as db:
            db.execute("DELETE FROM shards WHERE ref=? AND seq=?", (ref, seq))
        response = await run(build(), ref)
        assert len(calls) == 2
        assert response["gaps"][0]["reason"] == "analysis_checksum_failed"

    asyncio.run(scenario())


def test_storage_failure_preserves_unknown_outcome(fixture, monkeypatch):
    import sqlite3

    build, calls, _, _ = fixture
    server = build()

    async def scenario():
        ref = await plan(server, cache_mode="bypass")
        with server.series_store.tx() as db:
            db.execute("""CREATE TRIGGER full BEFORE INSERT ON shards
                BEGIN SELECT RAISE(ABORT, 'private disk error'); END""")
        failed = await run(server, ref)
        assert failed["data"]["task"]["state"] == "interrupted"
        assert "private disk error" not in str(failed)
        with server.series_store.tx() as db:
            db.execute("DROP TRIGGER full")
        assert (await run(build(), ref))["data"]["task"]["state"] == "interrupted"
        assert len(calls) == 1
        with monkeypatch.context() as m:

            def unavailable(*args, **kwargs):
                raise sqlite3.OperationalError("private disk error")

            m.setattr(sqlite3, "connect", unavailable)
            packet = await run(server, ref, "status")
            assert packet["gaps"][0]["reason"] == "analysis_storage_unavailable"
            assert "private disk error" not in str(packet)
        assert (await run(server, ref, "retry"))["status"] == "ok"

    asyncio.run(scenario())


def test_process_exit_during_read_requires_explicit_retry(fixture):
    import subprocess

    build, calls, _, _ = fixture
    server = build()

    async def scenario():
        ref = await plan(server, cache_mode="bypass")
        await run(server, ref, max_shards=1)
        worker = """
import os, sys
from pathlib import Path
from data_gateway.series_store import SeriesStore
store = SeriesStore(Path(sys.argv[1]))
ref = sys.argv[2]
with store.lease(ref) as held:
    assert held and store.mark(ref, 'running')
    print('running', flush=True)
    sys.stdin.readline()
    os._exit(17)
"""
        with subprocess.Popen(
            [sys.executable, "-c", worker, str(server.series_store.root), ref],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        ) as child:
            try:
                assert child.stdout.readline().strip() == "running"
                assert (await run(server, ref))["data"]["task"]["state"] == "running"
            finally:
                child.communicate("\n", timeout=10)
            assert child.returncode == 17
        reopened = build()
        status = await run(reopened, ref, "status")
        assert status["data"]["task"]["state"] == "interrupted"
        assert (await run(reopened, ref))["data"]["task"][
            "recovery"
        ] == "explicit_retry"
        assert len(calls) == 1
        assert (await run(reopened, ref, "retry"))["status"] == "ok"
        assert len(calls) == 3 and len(set(calls)) == 3

    asyncio.run(scenario())


def test_discovery_navigation_pins_revision_and_stops_after_replay(fixture):
    build, calls, profiles, _ = fixture
    server = build()

    async def scenario():
        first = await call(server, "discover_series_sources", query="region-a", limit=1)
        action = first["data"]["next_action"]
        assert (
            action["arguments"]["expected_catalog_revision"]
            == first["data"]["catalog_revision"]
        )
        second = await call(server, action["tool"], **action["arguments"])
        assert second["data"]["next_offset"] is None
        profiles[1]["revision"] = "v3"
        stale = await call(build(), action["tool"], **action["arguments"])
        assert stale["gaps"][0]["reason"] == "analysis_catalog_changed"
        assert "首页" in stale["gaps"][0]["message"]
        assert not calls
        ref = await plan(server)
        done = await run(server, ref)
        replay = done["data"]["next_action"]
        result = await call(server, replay["tool"], **replay["arguments"])
        assert "next_action" not in result["data"]
        assert len(calls) == 3

    asyncio.run(scenario())


def test_group_rejection_explains_resolution_before_read(fixture):
    build, calls, _, _ = fixture
    server = build()

    async def scenario():
        for group, reason, hint in [
            (1800, "analysis_incompatible_group", "整数倍"),
            (7200, "analysis_group_budget", "2048"),
        ]:
            packet = await call(
                server, "prepare_series_plan", **prepare(group_seconds=group)
            )
            assert packet["status"] == "error"
            assert packet["gaps"][0]["reason"] == reason
            assert hint in str(packet["gaps"][0])
        assert not calls
        await plan(server, group_seconds=1800, series_ids=["load"])
        assert not calls

    asyncio.run(scenario())


@pytest.mark.parametrize("problem", ["scope", "unit"])
def test_preflight_with_known_gap_avoids_short_read_but_allows_observations(
    fixture, problem
):
    build, calls, profiles, _ = fixture
    profiles[0][problem] = "gross" if problem == "scope" else "unknown"
    server = build()

    async def scenario():
        packet = await call(
            server, "prepare_series_plan", **prepare(execute_short=True)
        )
        data = packet["data"]
        assert not calls and not data["source_accessed"]
        assert not data["budget"]["short_eligible"] and "next_action" not in data
        if problem == "scope":
            assert data["comparison_blockers"] == ["scope"]
        else:
            assert "unit" in data["definitions"][0]["missing"]
        measured = await run(server, data["plan_ref"])
        assert calls and measured["status"] == "partial"
        comparison = measured["data"]["comparison"]
        assert comparison["difference"] is None
        assert "difference_directions" not in measured["data"]["result_scope"]
        assert set(data["comparison_blockers"]) <= set(comparison["blockers"])

    asyncio.run(scenario())


def test_misaligned_window_invites_correction_without_source_access(fixture):
    build, calls, _, _ = fixture
    server = build()
    response = asyncio.run(
        call(
            server,
            "discover_series_sources",
            query="load",
            start_time=START,
            end_time="2026-07-01T00:59:59+08:00",
        )
    )
    data = response["data"]
    assert data["candidates"][0]["missing"] == ["window_or_budget"]
    assert data["next_tool"] is None and "重新发现" in data["guidance"]
    action = data["next_action"]
    assert action["tool"] == "discover_series_sources"
    assert action["arguments"]["end_time"] == END
    assert action["arguments"]["expected_catalog_revision"] == data["catalog_revision"]
    fixed = asyncio.run(call(server, action["tool"], **action["arguments"]))
    assert not fixed["data"]["candidates"][0]["missing"]
    assert "next_action" not in fixed["data"]
    out = asyncio.run(
        call(
            server,
            "discover_series_sources",
            query="load",
            start_time=START,
            end_time="2026-07-01T01:59:59+08:00",
        )
    )
    assert "next_action" not in out["data"]
    assert not calls


def test_energy_counterparts_are_separate_bounded_and_authorized(fixture):
    build, calls, profiles, _ = fixture
    server = build()

    async def scenario():
        async def discover(engine):
            return (
                await call(
                    engine,
                    "discover_series_sources",
                    query="load",
                    operation="energy",
                    start_time=START,
                    end_time=END,
                )
            )["data"]

        found = await discover(server)
        assert found["total"] == 1 and found["candidates"][0]["id"] == "load"
        assert [x["id"] for x in found["energy_counterparts"]] == ["reported"]
        assert "arguments" not in str(found["energy_counterparts"])
        with access_scope(ProviderGrant(frozenset({"grid"}))):
            restricted = await discover(server)
            assert "energy_counterparts" not in restricted and "reported" not in str(
                restricted
            )
        profiles[1]["scope"] = "other"
        assert "energy_counterparts" not in await discover(build())
        profiles[1]["scope"] = profiles[0]["scope"]
        profiles.extend(
            [{**profiles[1], "id": "alternative" + str(i)} for i in range(6)]
        )
        many = await discover(build())
        assert many["more_counterparts"] and len(many["energy_counterparts"]) == 5
        assert not calls

    asyncio.run(scenario())


@pytest.mark.parametrize("operation", ["create", "append"])
def test_quota_rejection_still_reclaims_expired_jobs(tmp_path, operation):
    now = [0]
    store = SeriesStore(tmp_path, ttl=10, max_bytes=1024, clock=lambda: now[0])
    expired = store.create("A", {})
    assert store.mark(expired, "running")
    assert store.append(expired, 0, {"rows": [1]}, None, 0, True)
    now[0] = 1
    current = store.create("B", {})
    assert store.mark(current, "running")
    now[0] = 10
    oversized = {"rows": "x" * 1024}
    with pytest.raises(ValueError, match="analysis_storage_exhausted"):
        if operation == "create":
            store.create("C", oversized)
        else:
            store.append(current, 0, oversized, None, 0, True)
    with store.tx() as db:
        assert [r[0] for r in db.execute("SELECT ref FROM jobs")] == [current]
        assert db.execute("SELECT count(*) FROM shards").fetchone()[0] == 0
    assert store.load(current, "B")["state"] == "running"


@pytest.mark.parametrize("ids", [["load", "reported"], ["reported", "load"]])
def test_difference_directions_follow_input_order(fixture, ids):
    build, calls, _, _ = fixture
    server = build()

    async def scenario():
        ref = await plan(server, series_ids=ids)
        result = await run(server, ref)
        data = result["data"]
        directions = data["result_scope"]["difference_directions"]
        assert [directions[k]["id"] for k in ("left", "right")] == ids
        assert directions["unit"] == "MWh"
        assert directions["left_minus_right"] == data["comparison"]["difference"]
        assert directions["right_minus_left"] == ("2" if ids[0] == "load" else "-2")
        replay = await run(server, ref, action="replay")
        assert replay["data"]["result_scope"] == data["result_scope"]
        assert (
            replay["provenance"]["analysis"]["result_sha256"]
            == result["provenance"]["analysis"]["result_sha256"]
        )
        assert len(calls) == 3

    asyncio.run(scenario())
