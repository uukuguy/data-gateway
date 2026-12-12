"""Exercise two-month analysis via Capstone's actual HTTP adapter on loopback only."""

import argparse
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from secrets import token_hex
import socket
import sys
from tempfile import TemporaryDirectory

import pytest
import uvicorn

from data_gateway.http_middleware import BearerMiddleware
from scripts.benchmark_series_agent import setup
from scripts.validate_capstone_local_architecture import POLICY


async def check_limited(client, ref, power, reported):
    catalog = await client.prepare()

    async def call(name, **arguments):
        reply = await client.call("data_gateway_" + name, arguments, catalog)
        assert reported not in json.dumps(reply, ensure_ascii=False)
        return reply["structuredContent"]

    discovery = await call("discover_series_sources", query="青禾省")
    assert [row["id"] for row in discovery["data"]["candidates"]] == [power]
    args = dict(power_series_id=power, baseline_month="2025-07", target_month="2026-07")
    allowed = await call("prepare_monthly_comparison", **args)
    assert allowed["data"]["budget"]["planned_reads"] == 10
    denied = await call(
        "prepare_monthly_comparison", reported_series_id=reported, **args
    )
    assert denied["status"] == "error"
    for name, arguments in (
        ("run_series_plan", {"action": "replay"}),
        ("read_series_evidence", {"shard": 0}),
    ):
        packet = await call(name, plan_ref=ref, **arguments)
        assert packet["status"] == "error"
        assert packet["gaps"][0]["reason"] == "analysis_reference_unavailable"
    return dict(
        visible_sources=1,
        power_only_planned_reads=10,
        reported_rejected=True,
        replay_rejected=True,
        evidence_rejected=True,
    )


async def audit_inputs(call, ref, final, power, reported):
    """Reconstruct the July fixture from public evidence, without the gateway calculator."""
    shards = final["provenance"]["analysis"]["shards"]
    assert len(shards) == 15
    samples = {power: {}, reported: {}}
    pages = 0
    for seq, shard in enumerate(shards):
        source = shard["id"]
        assert shard["unit"] == {power: "MW", reported: "MWh"}[source]
        assert shard["status"] == "ok" and not shard["gaps"]
        rows = []
        # Seven days of hourly readings fit in two pages. Never follow an unbounded cursor.
        for offset in (0, 100):
            reply = await call(
                "read_series_evidence",
                plan_ref=ref,
                shard=seq,
                offset=offset,
                limit=100,
            )
            page = reply["data"]
            pages += 1
            assert (page["shard"], page["offset"]) == (seq, offset)
            assert page["plan_state"] == "succeeded"
            assert page["columns"] == ["time", "value"]
            assert page["evidence"] == {
                k: v for k, v in shard.items() if k != "input_sha256"
            }
            assert page["input_sha256"] == shard["input_sha256"]
            assert 0 < len(page["rows"]) <= 100
            rows.extend(page["rows"])
            if page["next_offset"] is None:
                break
            assert page["next_offset"] == len(rows) == 100
        else:
            raise AssertionError("unexpected evidence continuation")
        encoded = json.dumps(
            rows, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        )
        assert sha256(encoded.encode()).hexdigest() == shard["input_sha256"]
        start, end = shard["window"]
        for stamp, value in rows:
            assert start <= stamp < end and stamp not in samples[source]
            samples[source][stamp] = Decimal(str(value))

    summary = final["data"]["monthly_summary"]
    assert summary["timezone"] == "+08:00"
    hours = {}
    for label, year in (("baseline", 2025), ("target", 2026)):
        month = summary[label]
        assert month["month"] == f"{year}-07" and month["power_unit"] == "MW"
        start = datetime.fromisoformat(f"{year}-07-01T00:00:00+08:00")
        values = [
            samples[power].pop((start + timedelta(hours=h)).isoformat())
            for h in range(744)
        ]
        hours[label] = values
        assert max(values) == Decimal(month["peak"])
        assert sum(values) == Decimal(month["converted_energy_MWh"])
        assert sum(values) / 744 == Decimal(month["mean"])
    daily = [
        samples[reported].pop(f"2026-07-{day:02d}T00:00:00+08:00")
        for day in range(1, 32)
    ]
    assert not any(samples.values())
    delta = sum(hours["target"]) - sum(daily)
    target = summary["target"]
    assert sum(daily) == Decimal(target["reported_energy_MWh"])
    assert delta == Decimal(target["converted_minus_reported_MWh"])
    periods = summary["target_minus_baseline_by_time"]
    assert [(p["from_hour"], p["to_hour"]) for p in periods[:2]] == [(0, 12), (12, 24)]
    for period in periods:
        indices = [
            h for h in range(744) if period["from_hour"] <= h % 24 < period["to_hour"]
        ]
        increase = sum(hours["target"][h] - hours["baseline"][h] for h in indices)
        assert increase / len(indices) == Decimal(period["mean_increase"])
    return dict(
        pages=pages,
        verified_shards=len(shards),
        hourly_points=1488,
        daily_points=len(daily),
        converted_minus_reported_MWh=str(delta),
        periods_checked=len(periods),
    )


def inject_fault(patch, case):
    from scripts import series_fixture

    if case == "missing-report":
        report = series_fixture.report

        async def missing_report(object_id, start_time, end_time):
            packet = await report(object_id, start_time, end_time)
            if start_time.startswith("2026-07-08"):
                packet["data"]["rows"].pop()
            return packet

        patch.setattr(series_fixture, "report", missing_report)
        return

    power = series_fixture.power
    injected = False

    async def faulty_power(object_id, start_time, end_time):
        nonlocal injected
        packet = await power(object_id, start_time, end_time)
        if not injected and start_time.startswith("2025-07-08"):
            injected = True
            if case == "interrupted":
                raise RuntimeError("synthetic upstream interruption")
            packet["data"]["points"].pop()
        return packet

    patch.setattr(series_fixture, "power", faulty_power)


async def check_interruption(call, ref, reads):
    for action in ("advance", "status", "background", "advance"):
        packet = await call(
            "run_series_plan", expected="partial", plan_ref=ref, action=action
        )
        data = packet["data"]
        assert data["task"]["state"] == "interrupted"
        assert data["task"]["recovery"] == "explicit_retry"
        assert packet["gaps"][0]["reason"] == "analysis_outcome_unknown"
        assert "monthly_summary" not in data and "next_action" not in data
        assert not data.get("scheduled") and len(reads) == 2
    retained = await call("read_series_evidence", plan_ref=ref, shard=0, limit=1)
    assert retained["data"]["shard_count"] == 1
    assert retained["data"]["rows"] == [["2025-07-01T00:00:00+08:00", 107]]
    blocked = await call(
        "run_series_plan", expected="error", plan_ref=ref, action="replay"
    )
    assert blocked["gaps"][0]["reason"] == "analysis_not_complete"
    assert len(reads) == 2
    # Only the isolated fixture authorizes a retry after the failed call is accounted for.
    assert reads[1][2].startswith("2025-07-08")
    resumed = await call("run_series_plan", plan_ref=ref, action="retry", max_shards=16)
    assert len(reads) == 16 and reads[1] == reads[2] and len(set(reads)) == 15
    assert (
        resumed["data"]["monthly_summary"]["target"]["converted_minus_reported_MWh"]
        == "-31"
    )
    return resumed


async def check_missing(call, ref, reads, case):
    for action in ("advance", "replay"):
        packet = await call(
            "run_series_plan",
            expected="partial",
            plan_ref=ref,
            action=action,
            max_shards=16,
        )
        assert packet["gaps"][0]["reason"] == "analysis_unverified"
        data = packet["data"]
        summary = data["monthly_summary"]
        assert len(reads) == 15
        if case == "missing-report":
            assert data["series"][1]["valid"] == 30
            assert summary["target"]["reported_energy_MWh"] is None
            assert summary["target"]["converted_minus_reported_MWh"] is None
            assert (
                data["comparison"]["difference"] is None
                and data["comparison"]["blockers"]
            )
            assert "difference_directions" not in data["result_scope"]
            assert summary["target"]["converted_energy_MWh"] == "101928"
            assert summary["target_minus_baseline_by_time"][1]["mean_increase"] == "30"
            continue
        assert data["baseline"]["series"][0]["valid"] == 743
        assert all(
            summary["baseline"][key] is None
            for key in ("peak", "mean", "converted_energy_MWh")
        )
        assert not summary["target_minus_baseline_by_time"]
        assert not data["daily_period_change"]["largest_increase"]
        assert summary["target"]["converted_minus_reported_MWh"] == "-31"
    if case == "missing-report":
        page = await call("read_series_evidence", plan_ref=ref, shard=11, limit=10)
        rows = page["data"]["rows"]
        assert len(rows) == 6 and rows[-1][0] == "2026-07-13T00:00:00+08:00"
        assert len(reads) == 15
        return dict(
            reported_days=30,
            missing_time="2026-07-14T00:00:00+08:00",
            reconciliation_blocked=True,
            target_converted_MWh="101928",
        )
    page = await call("read_series_evidence", plan_ref=ref, shard=1, limit=200)
    rows = page["data"]["rows"]
    assert len(rows) == 167 and rows[-1][0] == "2025-07-14T22:00:00+08:00"
    assert len(reads) == 15
    return dict(
        baseline_hours=743,
        missing_time="2025-07-14T23:00:00+08:00",
        comparison_blocked=True,
        target_difference_MWh="-31",
    )


async def verify(client, limited, reads, case="complete"):
    catalog = await client.prepare()
    assert "progressive" in catalog
    steps = []

    async def call(name, *, expected="ok", **arguments):
        reply = await client.call("data_gateway_" + name, arguments, catalog)
        packet = reply["structuredContent"]
        assert (expected == "error" or not reply.get("isError")) and packet[
            "status"
        ] == expected, (
            name,
            packet.get("gaps"),
        )
        if case == "complete":
            steps.append(name)
        else:
            steps.append(
                dict(
                    tool=name,
                    action=arguments.get("action"),
                    status=packet["status"],
                    gaps=[gap["reason"] for gap in packet.get("gaps", [])],
                    source_reads=len(reads),
                )
            )
        return packet

    discovery = await call("discover_series_sources", query="青禾省")
    data = discovery["data"]
    (power,) = [c["id"] for c in data["candidates"] if c["unit"] == "MW"]
    (reported,) = [c["id"] for c in data["candidates"] if c["unit"] == "MWh"]
    plan = await call(
        "prepare_monthly_comparison",
        power_series_id=power,
        reported_series_id=reported,
        expected_catalog_revision=data["catalog_revision"],
        baseline_month="2025-07",
        target_month="2026-07",
        period_hours=12,
    )
    assert not reads and plan["data"]["budget"]["expected_points"] == 1519
    ref = plan["data"]["plan_ref"]
    if case != "complete":
        if case in ("missing", "missing-report"):
            audit = await check_missing(call, ref, reads, case)
        else:
            resumed = await check_interruption(call, ref, reads)
            audit = await audit_inputs(call, ref, resumed, power, reported)
            assert len(reads) == 16
            audit.update(
                automatic_retries=0, explicit_retries=1, retained_before_retry=1
            )
        return dict(
            scope="synthetic_loopback",
            case=case,
            model_called=False,
            source_reads=len(reads),
            steps=steps,
            evidence_audit=audit,
        )
    first = await call("run_series_plan", plan_ref=ref)
    assert first["data"]["remaining_shards"] == 7 and len(reads) == 8
    final = await call("run_series_plan", plan_ref=ref)
    assert len(reads) == 15
    summary = final["data"]["monthly_summary"]
    assert summary["baseline"]["converted_energy_MWh"] == str(117 * 744)
    assert summary["target"]["reported_energy_MWh"] == str(137 * 744 + 31)
    assert summary["target"]["converted_minus_reported_MWh"] == "-31"
    assert summary["target_minus_baseline_by_time"][1]["mean_increase"] == "30"
    replay = await call("run_series_plan", plan_ref=ref, action="replay")
    assert (
        replay["provenance"]["analysis"]["result_sha256"]
        == final["provenance"]["analysis"]["result_sha256"]
    )
    assert replay["data"]["monthly_summary"] == summary and len(reads) == 15
    audit = await audit_inputs(call, ref, final, power, reported)
    assert len(reads) == 15
    restricted = await check_limited(limited, ref, power, reported)
    assert len(reads) == 15
    return dict(
        limited=restricted,
        evidence_audit=audit,
        scope="synthetic_loopback",
        model_called=False,
        progressive=True,
        steps=steps,
        source_reads=len(reads),
        replay_reads=0,
        summary=summary,
    )


@asynccontextmanager
async def serve(root, app, data_gateway_mcp):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()

        def client(filename, secret):
            connection = root / filename
            connection.touch(mode=0o600)
            connection.write_text(
                json.dumps(
                    dict(
                        transport="streamable-http",
                        url=f"http://127.0.0.1:{sock.getsockname()[1]}/mcp",
                        headers={"Authorization": "Bearer " + secret},
                    )
                )
            )
            return data_gateway_mcp.DataGatewayMcp(connection, POLICY)

        server = uvicorn.Server(
            uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=2)
        )
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(30):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("Gateway failed to start")
                    await asyncio.sleep(0.01)
            yield client
        finally:
            server.should_exit = True
            await task


async def run(capstone_root, case="complete"):
    source = (capstone_root / "packages/capstone-agent/src").resolve()
    sys.path.insert(0, str(source))
    from capstone_agent import data_gateway_mcp

    adapter = Path(data_gateway_mcp.__file__).resolve()
    assert adapter.is_relative_to(source)
    with TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        root = Path(folder)
        patch.delenv("DATA_GATEWAY_ACCESS_FILE", raising=False)
        build, reads, profiles, _, _ = setup(root, patch, "july", 17)
        if case == "transition":
            from scripts.capstone_series_transition import verify_transition

            report = await verify_transition(
                root, patch, build, reads, profiles, data_gateway_mcp, serve
            )
        else:
            if case != "complete":
                inject_fault(patch, case)
            token = token_hex(24)
            limited_token = token_hex(24)
            app = BearerMiddleware(
                build().streamable_http_app(),
                token,
                grants={limited_token: {"providers": ["grid"]}},
            )
            async with serve(root, app, data_gateway_mcp) as client:
                report = await verify(
                    client("connection.json", token),
                    client("limited.json", limited_token),
                    reads,
                    case,
                )
        report["adapter_sha256"] = sha256(adapter.read_bytes()).hexdigest()
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capstone-root", type=Path, default=Path("../capstone"))
    parser.add_argument(
        "--case",
        choices=["complete", "missing", "missing-report", "interrupted", "transition"],
        default="complete",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable Python assertions for acceptance")
    print(
        json.dumps(
            asyncio.run(run(args.capstone_root, args.case)),
            ensure_ascii=False,
            indent=2,
        )
    )
