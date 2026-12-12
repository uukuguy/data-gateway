"""Exercise two-month analysis via Capstone's actual HTTP adapter on loopback only."""

import argparse
import asyncio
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
    restricted = await check_limited(limited, ref, power, reported)
    assert len(reads) == 15
    return dict(
        limited=restricted,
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
