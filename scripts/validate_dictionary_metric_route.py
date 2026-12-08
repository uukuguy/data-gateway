"""Replay one bounded dictionary-to-national-query acceptance case over MCP."""

import argparse
import asyncio
from datetime import datetime
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo

from data_gateway.mcp_provider_connection import connect_mcp_provider

CHINA = ZoneInfo("Asia/Shanghai")


def local_time(value):
    if isinstance(value, int) and not isinstance(value, bool):
        return datetime.fromtimestamp(value / 1000, tz=CHINA)
    stamp = datetime.fromisoformat(value)
    return stamp.replace(tzinfo=CHINA) if stamp.tzinfo is None else stamp.astimezone(CHINA)


def validate_rows(data, case):
    rows, source_codes = data["rows"], data["source_codes"]
    if not rows or len(rows) != len(source_codes) or data.get("next_cursor") or data.get("partial"):
        raise ValueError("Expected a complete nonempty bounded result")
    start, end = (local_time(case[key]) for key in ("start_time", "end_time"))
    seen = set()
    finite_slots = 0
    for row, codes in zip(rows, source_codes):
        for column, key in (("ID", "object_id"), ("DATASOURCE_ID", "source_id"), ("MEAS_TYPE", "metric_id")):
            if (codes.get(column) or row.get(column)) != case[key]:
                raise ValueError(f"Result does not match requested {column}")
        stamp = local_time(row["CREATE_TIME"])
        if stamp in seen or not start <= stamp < end:
            raise ValueError("Duplicate or out-of-window result timestamp")
        seen.add(stamp)
        for slot in range(60):
            try:
                value = float(row.get(f"V{slot:02}"))
            except (TypeError, ValueError):
                continue
            finite_slots += math.isfinite(value)
    if not finite_slots:
        raise ValueError("Result contained no finite minute values")
    return {"hourly_rows": len(rows), "finite_minute_slots": finite_slots}


async def replay(session, case):
    quality_gaps = set()

    async def call(name, args):
        response = await session.call_tool(name, args)
        result = response.structuredContent or {}
        reasons = {gap.get("reason") for gap in result.get("gaps", [])}
        status = result.get("status")
        allowed_partial = (name != "resolve_gateway_metric_query" and status == "partial"
                           and reasons <= {"row_identity_unverified"})
        if response.isError or (status != "ok" and not allowed_partial):
            raise ValueError(f"{name} failed: {reasons or 'tool error'}")
        quality_gaps.update(reasons)
        return result["data"]

    resolution = await call("resolve_gateway_metric_query", case)
    if resolution["tool"] != "prepare_national_query" or resolution["requested_window_verified"]:
        raise ValueError("Unexpected dictionary route or verification claim")
    prepared = await call(resolution["tool"], resolution["arguments"])
    job = prepared["job_id"]
    progress = await call("advance_national_query", {"job_id": job, "max_pages": 1})
    if progress["state"] != "succeeded":
        raise ValueError(f"Bounded national query did not succeed: {progress['state']}")
    data = await call("read_national_result", {"job_id": job, "limit": 24})
    return {"job_id": job, **validate_rows(data, case), "quality_gaps": sorted(quality_gaps)}


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connection", type=Path)
    parser.add_argument("case", type=Path, help="JSON object matching resolve_gateway_metric_query input")
    args = parser.parse_args()
    config = json.loads(args.connection.read_text(encoding="utf-8"))
    case = json.loads(args.case.read_text(encoding="utf-8"))
    async with connect_mcp_provider(config["url"], headers=config.get("headers"), timeout=60) as owner:
        print(json.dumps(await replay(owner.session, case)))


if __name__ == "__main__":
    asyncio.run(main())
