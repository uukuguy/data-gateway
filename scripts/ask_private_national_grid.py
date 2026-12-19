"""Run a grid penetration question through local Ollama and the historical MCP service."""

import asyncio
import json
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def plan(question):
    schema = dict(
        type="object",
        properties={k: dict(type="string", minLength=1) for k in ("grid", "day", "wind", "pv", "received")},
    )
    schema["required"] = list(schema["properties"])
    messages = [
        dict(
            role="system",
            content="提取单日省网新能源出力渗透率问题。grid 是原文电网全名，day 为 YYYY-MM-DD，wind、pv、received 分别逐字摘录风电、光伏、分母指标全称，保留口径。请填写下列各项。仅返回 JSON 对象。",
        ),
        dict(role="user", content=question),
    ]
    async with httpx.AsyncClient(base_url="http://127.0.0.1:11434", trust_env=False, timeout=120) as client:
        reply = await client.post(
            "/api/chat",
            json=dict(
                model="Qwen3-4B-Instruct-2507:Q8_0",
                messages=messages,
                stream=False,
                format=schema,
                options=dict(temperature=0, seed=42, num_predict=320),
            ),
        )
        reply.raise_for_status()
        return json.loads(reply.json()["message"]["content"])


async def answer(session, question):
    intent = await plan(question)
    roles = ("wind", "pv", "received")
    grid = intent["grid"]
    goals = [intent[k] for k in roles]
    if not all(x and x in question for x in [grid, *goals]) or len(set(goals)) != 3:
        raise ValueError("请明确电网及三个分项的原文口径")
    day = date.fromisoformat(intent["day"])
    if day.isoformat() not in question and f"{day.year}年{day.month}月{day.day}日" not in question:
        raise ValueError("需明确原题日期")
    window = dict(start_time=f"{day}T00:00:00+08:00", end_time=f"{day + timedelta(days=1)}T00:00:00+08:00")

    async def call(name, **args):
        response = await session.call_tool(name, args)
        packet = response.structuredContent
        if not packet or packet["status"] not in ("ok", "partial"):
            raise ValueError(f"{name} 未获得可用结果")
        return packet["data"]

    discovery = await call("discover_national_bus", object_name=grid, business_goals=goals, **window)
    rows = discovery["business_resolutions"]
    if len(rows) != 3 or not all(r.get("object") and r.get("metric") for r in rows):
        raise ValueError("对象或指标需要澄清")
    (obj,) = {r["object"]["id"] for r in rows}
    (method,) = {r["metric_owner"]["measurement_method"] for r in rows}
    metrics = [r["metric"]["MEAS_ID"] for r in rows]
    bindings = await call(
        "discover_national_measurements",
        method=method,
        object_ids=[obj],
        metric_ids=metrics,
        lookup_source=True,
        **window,
    )
    absent = [
        goals[metrics.index(row["metric_id"])]
        for row in bindings["batch_results"]
        if not row["candidate_bindings"]
    ]
    if absent:
        return dict(grid=grid, date=str(day), unavailable=absent, reason="未收录该窗口，不能推断总线缺测")
    sources = {
        r["metric_id"]: {b["data_source_id"] for b in r["candidate_bindings"] if b["evidence"]["samples"]}
        for r in bindings["batch_results"]
    }
    missing = [goal for goal, mid in zip(goals, metrics) if not sources.get(mid)]
    if missing:
        return dict(
            grid=grid, date=str(day), unavailable=missing, reason="该窗口已查过但未返回样本，无法计算"
        )
    common = set.intersection(*sources.values())
    if len(common) != 1:
        raise ValueError("无唯一共同来源，需核对口径")
    inputs = []
    for alias, metric in zip(roles, metrics):
        task = await call(
            "prepare_national_measurement_query",
            method=method,
            object_ids=[obj],
            metric_id=metric,
            data_source_id=next(iter(common)),
            wait_seconds=15,
            **window,
        )
        if not task["execution_complete"] or task["point_count"] != 1440:
            raise ValueError("原窗口分钟覆盖不完整")
        inputs.append(dict(alias=alias, job_id=task["job_id"]))
    result = await call(
        "analyze_national_measurement_series",
        inputs=inputs,
        expressions=[
            dict(name="pct", op="ratio", numerator=["wind", "pv"], denominator="received", scale=100)
        ],
    )
    (entry,) = result["results"]
    if not entry["aligned_valid_count"]:
        raise ValueError("无可计算的同步有效点")
    parts = entry["max_components"]
    return dict(
        grid=grid,
        date=str(day),
        metrics=metrics,
        aligned=entry["aligned_valid_count"],
        peak_percent=entry["max"],
        peak_time=entry["max_time"],
        renewable=str(Decimal(parts["wind"]) + Decimal(parts["pv"])),
        received=parts["received"],
        business_quality="unknown",
        unit="unknown",
    )


def local_session():
    import os
    from data_gateway.client import connect

    path = Path(__file__).resolve().parents[1] / "runtime/connections/local-integration.json"
    config = json.loads(path.read_text())
    if config["url"] != "http://127.0.0.1:18001/mcp":
        raise ValueError("Expected local integration URL")
    os.environ["DATA_GATEWAY_TOKEN"] = config["headers"]["Authorization"].split()[1]
    return connect(None, config["url"])


async def main():
    if "--local-integration" in sys.argv:
        async with local_session() as session:
            print(json.dumps(await answer(session, sys.stdin.read().strip()), ensure_ascii=False))
        return
    params = StdioServerParameters(
        command=sys.executable, args=[str(Path(__file__).with_name("private_national_atlas.py"))]
    )
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
        await session.initialize()
        print(json.dumps(await answer(session, sys.stdin.read().strip()), ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
