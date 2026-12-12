"""Exercise two-month analysis via Capstone's actual HTTP adapter on loopback only."""

import argparse
import asyncio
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


async def verify(client, limited, reads):
    catalog = await client.prepare()
    assert "progressive" in catalog
    steps = []

    async def call(name, **arguments):
        reply = await client.call("data_gateway_" + name, arguments, catalog)
        packet = reply["structuredContent"]
        assert not reply.get("isError") and packet["status"] == "ok", (
            name,
            packet.get("gaps"),
        )
        steps.append(name)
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


async def run(capstone_root):
    source = (capstone_root / "packages/capstone-agent/src").resolve()
    sys.path.insert(0, str(source))
    from capstone_agent import data_gateway_mcp

    adapter = Path(data_gateway_mcp.__file__).resolve()
    assert adapter.is_relative_to(source)
    with (
        TemporaryDirectory() as folder,
        pytest.MonkeyPatch.context() as patch,
        socket.socket() as sock,
    ):
        root = Path(folder)
        patch.delenv("DATA_GATEWAY_ACCESS_FILE", raising=False)
        build, reads, _, _, _ = setup(root, patch, "july", 17)
        token = token_hex(24)
        limited_token = token_hex(24)
        app = BearerMiddleware(
            build().streamable_http_app(),
            token,
            grants={limited_token: {"providers": ["grid"]}},
        )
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
            report = await verify(
                client("connection.json", token),
                client("limited.json", limited_token),
                reads,
            )
            report["adapter_sha256"] = sha256(adapter.read_bytes()).hexdigest()
            return report
        finally:
            server.should_exit = True
            await task


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capstone-root", type=Path, default=Path("../capstone"))
    if not __debug__:
        parser.error("Enable Python assertions for acceptance")
    print(
        json.dumps(
            asyncio.run(run(parser.parse_args().capstone_root)),
            ensure_ascii=False,
            indent=2,
        )
    )
