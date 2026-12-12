"""Two deterministic local providers for isolated series tests and benchmarks."""

import asyncio
import json
import sys

from data_gateway.server import create_server
from data_gateway.series_analysis import Series
from data_gateway.service import Gateway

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


def synthetic_gateway(tmp_path, monkeypatch):
    calls = []
    options = {}
    module = sys.modules[__name__]

    async def power(object_id, start_time, end_time):
        calls.append(("power", object_id, start_time, end_time))
        if "async_power" in options:
            return await options["async_power"](object_id, start_time, end_time)
        if "power" in options:
            return options["power"](start_time, end_time)
        if options.get("batch"):
            from datetime import datetime, timedelta

            start = datetime.fromisoformat(start_time)
            return {
                "status": "ok",
                "data": {
                    "unit": "MW",
                    "points": [
                        {"time": (start + timedelta(seconds=i)).isoformat(), "value": i}
                        for i in range(options["batch"])
                    ],
                },
            }
        if options.get("slow"):
            await options["slow"].wait()
        if options.get("fail"):
            raise RuntimeError("fixture interrupted")
        return {
            "status": "ok",
            "data": {
                "unit": "MW",
                "points": [
                    {"time": start_time, "value": 100 if start_time == START else 120}
                ],
            },
        }

    async def report(object_id, start_time, end_time):
        calls.append(("report", object_id, start_time, end_time))
        if "report" in options:
            return options["report"](start_time, end_time)
        return {
            "status": "ok",
            "data": {
                "unit": "MWh",
                "rows": [{"id": object_id, "stamp": start_time, "energy": 112}],
            },
        }

    sources = []
    for name, handler, provider in [
        ("power", power, "grid"),
        ("report", report, "audit"),
    ]:
        monkeypatch.setattr(module, name, handler, raising=False)
        path = tmp_path / (name + ".json")
        path.write_text(
            json.dumps(
                {
                    "contract_version": 1,
                    "id": name,
                    "title": name,
                    "description": name,
                    "provider": provider,
                    "version": "1",
                    "metadata": {"provider_id": provider},
                    "tools": [
                        {
                            "name": name,
                            "description": name,
                            "input_schema": {
                                "type": "object",
                                "properties": {
                                    k: {"type": "string"}
                                    for k in ["start_time", "end_time", "object_id"]
                                },
                                "required": ["start_time", "end_time", "object_id"],
                                "additionalProperties": False,
                            },
                            "output_schema": {"type": "object"},
                            "annotations": {
                                "readOnlyHint": True,
                                "destructiveHint": False,
                                "openWorldHint": False,
                            },
                            "environment_required": False,
                            "execution": {
                                "kind": "local",
                                "target": __name__ + ":" + name,
                            },
                        }
                    ],
                }
            )
        )
        sources.append(str(path))
    cfg = tmp_path / "gateway.json"
    cfg.write_text(
        json.dumps({"toolset_sources": sources, "limits": {"cache_path": None}})
    )
    directory = tmp_path / "directory.json"
    profiles = [
        profile(chunk_seconds=1800, cache_seconds=90, aliases=["负荷"]).model_dump(),
        profile(
            id="reported",
            provider="audit",
            tool="report",
            unit="MWh",
            sampling="interval_total",
            arguments={"object_id": "B"},
            object_id="B",
            seconds=3600,
            rows_field="rows",
            time_field="stamp",
            value_field="energy",
            object_field="id",
            cache_seconds=90,
        ).model_dump(),
    ]
    monkeypatch.setenv("DATA_GATEWAY_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DATA_GATEWAY_SERIES_CATALOG", str(directory))

    def build():
        directory.write_text(
            json.dumps({"schema": "gateway-series/1", "series": profiles})
        )
        return create_server(Gateway.from_file(cfg))

    return build, calls, profiles, options


def prepare(**kwargs):
    return {
        "series_ids": ["load", "reported"],
        "start_time": START,
        "end_time": END,
        "operation": "energy",
        **kwargs,
    }


async def call(server, name, **arguments):
    reply = await server.call_tool(name, arguments)
    return reply.structuredContent


async def plan(server, **kwargs):
    packet = await call(server, "prepare_series_plan", **prepare(**kwargs))
    assert packet["status"] == "ok", packet
    return packet["data"]["plan_ref"]


async def run(server, ref, action="advance", **kwargs):
    return await call(server, "run_series_plan", plan_ref=ref, action=action, **kwargs)
