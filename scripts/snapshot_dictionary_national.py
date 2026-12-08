"""Capture raw and translated rows from the published national directory tool."""

import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gateway.mcp_provider_connection import connect_mcp_provider

KINDS = ("types", "tables", "fields", "metrics")


async def capture(session, output, *, instance=None):
    counts = {}
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as directory:
        temporary = Path(directory) / "snapshot.jsonl"
        with temporary.open("w", encoding="utf-8") as stream:
            for kind in KINDS:
                page = 1
                collected = 0
                expected = None
                while True:
                    response = await session.call_tool("search_national_directory", {
                        "kind": kind, "page_index": page, "limit": 200, "access_mode": "source",
                    })
                    result = response.structuredContent or {}
                    if response.isError or result.get("status") != "ok":
                        raise ValueError(f"National directory unavailable for {kind} page {page}")
                    result = result["data"]
                    if result.get("source_accessed") is not True or result.get("read_from") != "source":
                        raise ValueError(f"National {kind} page {page} has no live source receipt")
                    rows, codes = result["rows"], result["codes"]
                    if expected is None:
                        expected = result["reported_count"]
                    if expected != result["reported_count"] or len(rows) != len(codes):
                        raise ValueError(f"Inconsistent national {kind} page {page}")
                    for position, (row, raw_codes) in enumerate(zip(rows, codes), 1):
                        stream.write(json.dumps({
                            "kind": kind, "page": page, "position": position,
                            "attributes": row, "source_codes": raw_codes,
                        }, ensure_ascii=False) + "\n")
                    collected += len(rows)
                    successor = result["next_page"]
                    if successor is None:
                        if collected != expected:
                            raise ValueError(f"Incomplete national {kind}: {collected}/{expected}")
                        break
                    if successor != page + 1 or not rows or collected >= expected:
                        raise ValueError(f"Invalid continuation for national {kind} page {page}")
                    page = successor
                counts[kind] = collected
            stream.write(json.dumps({
                "kind": "manifest", "source": "epri-national-dispatch-bus",
                "finished_at": datetime.now(timezone.utc).isoformat(), "counts": counts,
                "transaction_snapshot_verified": False,
                "access_mode": "source", "instance": instance,
            }) + "\n")
        temporary.replace(output)
    return counts


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connection", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    config = json.loads(args.connection.read_text(encoding="utf-8"))
    async with connect_mcp_provider(config["url"], headers=config.get("headers")) as connection:
        session = connection.session
        response = await session.call_tool("discover_gateway", {})
        discovery = response.structuredContent or {}
        if response.isError or discovery.get("status") != "ok":
            raise ValueError("Gateway discovery did not authorize national capture")
        data = discovery["data"]
        if not any(provider.get("id") == "epri-national-dispatch-bus" for provider in data.get("providers", [])):
            raise ValueError("The selected gateway connection does not publish the national provider")
        instance = {
            key: data["instance"].get(key)
            for key in ("instance_id", "instance_name", "release", "data_environment")
        }
        expected_instance = config.get("expected_instance_id")
        if expected_instance is not None and instance["instance_id"] != expected_instance:
            raise ValueError("The MCP gateway identity differs from the connection configuration")
        print(json.dumps(await capture(session, args.output, instance=instance)))


if __name__ == "__main__":
    asyncio.run(main())
