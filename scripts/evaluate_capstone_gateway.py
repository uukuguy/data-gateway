"""Read-only acceptance through Capstone's actual adapter on the local integration gateway."""

import asyncio
import json
from pathlib import Path
from time import perf_counter

from capstone_agent.data_gateway_mcp import DataGatewayMcp

ROOT = Path(__file__).resolve().parents[1]


async def evaluate():
    path = ROOT / "runtime/connections/local-integration.json"
    if json.loads(path.read_text())["url"] != "http://127.0.0.1:18001/mcp":
        raise ValueError("Expected local integration")
    client = DataGatewayMcp(
        path,
        {
            "schema": "capstone-data-gateway/2",
            "resource_id": "data-gateway",
            "namespace": "data_gateway_",
            "admission": "trusted-service-safe-effects",
        },
    )
    start = perf_counter()
    catalog = await client.prepare()
    report = {
        "admitted": len(catalog["tools"]),
        "progressive": "progressive" in catalog,
        "prepare_ms": round((perf_counter() - start) * 1000),
        "calls": [],
    }

    async def call(name, arguments):
        start = perf_counter()
        reply = await client.call("data_gateway_" + name, arguments, catalog)
        packet = reply["structuredContent"]
        report["calls"].append(
            {
                "name": name,
                "status": packet["status"],
                "elapsed_ms": round((perf_counter() - start) * 1000),
            }
        )
        return packet

    queries = ["SG_CON_SECTION_B", "SG_CON_HVDCSYS_B", "SG_DEV_ACLINE_B"]
    batch = await call("search_gateway_dictionary", {"queries": queries, "limit": 2})
    assert batch["status"] == "ok" and report["progressive"]
    hits = batch["data"]["query_hits"]
    assert [item["query"] for item in hits] == queries
    assert all(0 < hit["returned"] == len(hit["rows"]) <= 2 for hit in hits)
    report["dictionary_revision"] = batch["data"]["revision"]
    for hit in hits:
        single = await call(
            "search_gateway_dictionary",
            {
                "query": hit["query"],
                "limit": 2,
                "expected_revision": batch["data"]["revision"],
            },
        )
        assert single["status"] == "ok"
        assert (
            hit["rows"] == single["data"]["rows"]
            and hit["next_offset"] == single["data"]["next_offset"]
        )
    report["hits"] = [hit["returned"] for hit in hits]
    report["batch_matches_individual"] = True
    report["business_definition_verified"] = False
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions must be enabled")
    asyncio.run(evaluate())
