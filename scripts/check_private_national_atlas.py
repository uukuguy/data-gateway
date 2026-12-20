"""Run private, network-denied MCP integration checks without printing production values."""

import asyncio
import json
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from scripts.replay_national_grid_day import METRICS, load_pack, replay
from scripts.validate_national_atlas import CASES

WINDOW = dict(start_time="2026-12-01T00:00:00+08:00", end_time="2026-12-02T00:00:00+08:00")


async def check(session, *, local=False):
    async def call(name, **kwargs):
        reply = await session.call_tool(name, kwargs)
        packet = reply.structuredContent
        if reply.isError or not packet or packet["status"] not in ("ok", "partial"):
            raise RuntimeError(name)
        provenance = packet["provenance"]
        assert provenance["data_environment"] == "private_offline_replay"
        assert not provenance["source_accessed"]
        return packet

    for kind, name, goals, expected in CASES:
        packet = await call("discover_national_bus", object_type=kind, object_name=name, business_goals=goals)
        rows = packet["data"]["business_resolutions"]
        assert [r.get("metric", {}).get("MEAS_ID") or r["state"] for r in rows] == expected, goals
        assert not name or all(r.get("object") for r in rows)
    print("业务发现通过", len(CASES))
    page, total = 1, 0
    while page:
        data = (await call("search_national_directory", kind="metrics", page_index=page, limit=200))["data"]
        for row in data["rows"]:
            assert row["metric_owner"]["object_table"]
        total += len(data["rows"])
        page = data["next_page"]
    assert total == data["reported_count"]
    print("指标声明逐页核对通过", total)

    if local:
        tool_names = {t.name for t in (await session.list_tools()).tools}
        assert "discover_data_inventory" not in tool_names, "Expected pure national single-source without grid-default"
        assert "discover_data_capabilities" in tool_names
        resources = {str(r.uri) for r in (await session.list_resources()).resources}
        assert "gateway://instance-profile/v1" in resources
        assert "gateway://directory-facts/v1" in resources
        profile_raw = (await session.read_resource("gateway://instance-profile/v1")).contents[0].text
        assert len(profile_raw.encode("utf-8")) <= 8192
        profile = json.loads(profile_raw)
        assert profile["schema"] == "gateway-instance-profile/1"
        assert profile["provider_id"] == "epri-national-dispatch-bus"
        assert profile["data_environment"] == "private_offline_replay"
        facts_raw = (await session.read_resource("gateway://directory-facts/v1")).contents[0].text
        facts = json.loads(facts_raw)
        assert facts["schema"] == "gateway-directory-facts/1"
        assert facts["provider_id"] == "epri-national-dispatch-bus"
        assert all(m.get("unit") and m["unit"] != "unknown" for m in facts.get("metrics", []))
        for i, year, expected in [
            (0, 2026, "complete"),
            (1, 2026, "no_valid_samples"),
            (0, 2040, "not_captured"),
            (2, 2026, "needs_clarification"),
        ]:
            _, grid, goals, _ = CASES[i]
            reply = await session.call_tool(
                "discover_data_capabilities",
                dict(
                    object_name=grid,
                    business_goals=goals,
                    **{k: v.replace("2026", str(year)) for k, v in WINDOW.items()},
                ),
            )
            packet = reply.structuredContent
            (route,) = packet["data"]["checks"]
            actions = packet["provenance"]["next_actions"]
            if expected == "complete":
                assert route["state"] == "complete" and len(actions) == 3
                assert len({a["arguments"]["data_source_id"] for a in actions}) == 1
            else:
                assert not actions and packet["status"] == "partial"
                assert route["state"] == expected or route["metrics"][0]["state"] == expected
        print("纯国调单源画像、目录单位、通用入口同源/缺测/未收录/口径澄清通过")
    if not local:

        async def inventory(tool, **kw):
            reply = await session.call_tool(tool, kw)
            if reply.isError:
                raise RuntimeError(tool)
            return reply.structuredContent or json.loads(reply.content[0].text)

        for method in (
            "GeneratorDevMeasure",
            "HvdcsysConMeasure",
            "PlantConMeasure",
            "SectionConMeasure",
            "PwrgridConMeasure",
        ):
            windows = (await inventory("list_offline_windows", method=method))["windows"]
            args = next(w for w in windows if w["samples"])
            from datetime import timedelta

            start = datetime.fromisoformat(args["start_time"])
            end = min(start + timedelta(hours=6), datetime.fromisoformat(args["end_time"]))
            args.pop("samples")
            args["end_time"] = end.isoformat()
            task = (await call("prepare_national_measurement_query", **args, wait_seconds=10))["data"]
            assert task["execution_complete"] and task["point_count"] > 0, method
            print("量测工具链通过", method)
        offset = 0
        shapes = []
        while offset is not None:
            page = await inventory("list_offline_queries", offset=offset)
            shapes.extend(page["requests"])
            offset = page["next_offset"]
        tables = set()
        for args in shapes:
            task = (await call("prepare_national_query", **args))["data"]
            assert task["state"] == "succeeded"
            first = (await call("read_national_result", job_id=task["job_id"], limit=2))["data"]
            assert len(first["rows"]) == min(2, task["stored_rows"])
            tables.add(args["table"])
        print("结构化查询条件、覆盖表数", len(shapes), len(tables))

    for grid, case in load_pack().items():
        reference = replay(grid, case)
        packet = await call("discover_national_bus", object_name=grid, business_goals=CASES[0][2], **WINDOW)
        actions = packet["provenance"]["next_actions"]
        assert actions
        methods = {a["arguments"]["method"] for a in actions}
        objects = {tuple(a["arguments"]["object_ids"]) for a in actions}
        ids = [
            mid
            for a in actions
            for mid in (a["arguments"].get("metric_ids") or [a["arguments"]["metric_id"]])
        ]
        (method,) = methods
        (objects,) = objects
        bindings = (
            await call(
                "discover_national_measurements",
                method=method,
                object_ids=list(objects),
                metric_ids=ids,
                lookup_source=True,
                **WINDOW,
            )
        )["data"]["batch_results"]
        assert {row["metric_id"] for row in bindings} == set(METRICS.values())
        common = set.intersection(
            *[
                {b["data_source_id"] for b in row["candidate_bindings"] if b["evidence"]["samples"]}
                for row in bindings
                if any(b["evidence"]["samples"] for b in row["candidate_bindings"])
            ]
        )
        (source,) = common
        inputs = []
        for alias, metric in METRICS.items():
            (row,) = [r for r in bindings if r["metric_id"] == metric]
            (candidate,) = [b for b in row["candidate_bindings"] if b["data_source_id"] == source]
            args = {k: candidate[k] for k in ("method", "object_ids", "metric_id", "data_source_id")}
            status = (await call("prepare_national_measurement_query", **args, **WINDOW))["data"]
            job = status["task"]["task_ref"]
            await call("fetch_national_measurements", job_id=job, max_calls=10)
            status = (await call("get_national_measurement_query", job_id=job))["data"]
            assert status["state"] == "succeeded"
            cursor, actual = None, []
            while True:
                data = (await call("read_national_measurements", job_id=job, cursor=cursor, limit=250))[
                    "data"
                ]
                actual.extend(data["points"])
                cursor = data["next_cursor"]
                if not cursor:
                    break
            expected = case["series"][alias]
            assert len(actual) == len(expected) == status["point_count"]
            for point, raw in zip(actual, expected, strict=True):
                assert datetime.fromisoformat(point["time"]) == datetime.fromisoformat(raw["time"])
                assert Decimal(point["value"]) == Decimal(raw["value"]) and point["quality"] == raw["quality"]
            inputs.append(dict(alias=alias, job_id=job))
        data = (
            await call(
                "analyze_national_measurement_series",
                inputs=inputs,
                expressions=[
                    dict(name="pct", op="ratio", numerator=["wind", "pv"], denominator="received", scale=100)
                ],
            )
        )["data"]
        assert data["results"][0] == case["reference"]
        print(grid, "逐点与三区对照通过", sum(reference["counts"].values()), "对齐", reference["aligned"])
        missing = await session.call_tool(
            "prepare_national_measurement_query",
            dict(args, start_time="2040-01-01T00:00:00+08:00", end_time="2040-01-02T00:00:00+08:00"),
        )
        assert missing.structuredContent["status"] in ("error", "unavailable")


def check_archive():
    from scripts.private_national_atlas import (
        database,
        list_offline_windows,
        millis,
        transport,
    )

    offset, count, empty, samples = 0, 0, 0, 0
    with database() as db:
        while offset is not None:
            page = list_offline_windows(offset=offset)
            for window in page["windows"]:
                (obj,) = window["object_ids"]
                lo, hi = millis(window["start_time"]), millis(window["end_time"])
                params = dict(
                    ids=[dict(sgDevId=obj)],
                    measType=window["metric_id"],
                    dataSourceId=window["data_source_id"],
                    timeSpace=window["sample_minutes"],
                    startTime=lo,
                    endTime=hi,
                )
                request = dict(
                    service="dcloud.bigdata.measure.replay", method=window["method"], params=params
                )
                points = transport(request, 0)["body"]["result"][obj]
                assert len(points) == window["samples"]
                assert all(lo <= p["time"] < hi for p in points)
                count += 1
                empty += not points
                samples += len(points)
            offset = page["next_offset"]
        expected = db.execute(
            "SELECT count(*) FROM (SELECT DISTINCT method,metric,source,step,lo,hi,obj FROM windows)"
        ).fetchone()[0]
        assert count == expected
    print("全部去重窗口、空窗、点数", count, empty, samples)


async def main():
    if "--local-integration" in sys.argv:
        from scripts.ask_private_national_grid import local_session

        async with local_session() as session:
            print("本地联调工具数", len((await session.list_tools()).tools))
            await check(session, local=True)
        return
    check_archive()
    params = StdioServerParameters(
        command=sys.executable, args=[str(Path(__file__).with_name("private_national_atlas.py"))]
    )
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
        await session.initialize()
        await check(session)


if __name__ == "__main__":
    asyncio.run(main())
