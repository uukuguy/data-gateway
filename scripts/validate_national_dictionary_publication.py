"""Reconcile all published national metric rows with their authorized snapshot."""

import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path

from data_gateway.mcp_provider_connection import connect_mcp_provider


async def verify(session, snapshot, business_evidence=None, check_business_tables=False):
    expected = {}
    national_tables = set()
    manifest = None
    with snapshot.open(encoding="utf-8") as stream:
        for row in map(json.loads, stream):
            if row["kind"] == "manifest":
                manifest = row
            elif row["kind"] == "tables" and check_business_tables:
                national_tables.add(row["source_codes"].get("TABLE_NAME_ENG")
                                    or row["attributes"]["TABLE_NAME_ENG"])
            elif row["kind"] == "metrics":
                key = row["page"], row["position"]
                if key in expected:
                    raise ValueError(f"Repeated source metric coordinate: {key}")
                expected[key] = row
    if manifest is None or len(expected) != manifest["counts"]["metrics"]:
        raise ValueError("On-disk metric snapshot is incomplete")
    original_count = len(expected)

    async def call(name, args):
        response = await session.call_tool(name, args)
        body = response.structuredContent or {}
        if response.isError or body.get("status") != "ok":
            raise ValueError((name, body.get("status"), [g["reason"] for g in body.get("gaps", [])]))
        return body["data"]

    instance = (await call("discover_gateway", {}))["instance"]["instance_id"]
    if instance != manifest["instance"]["instance_id"]:
        raise ValueError("Acceptance endpoint differs from snapshot origin")

    offset, revision, request_count = 0, None, 0
    while offset is not None:
        data = await call("search_gateway_national_catalog", {
            "kind": "metrics", "offset": offset, "limit": 100, "expected_revision": revision,
        })
        request_count += 1
        if data["snapshot"] != manifest or (revision is not None and data["revision"] != revision):
            raise ValueError("Published snapshot identity or revision changed")
        revision = data["revision"]
        rows = data["rows"]
        for row in rows:
            key = row["page"], row["position"]
            if expected.pop(key, None) != row:
                raise ValueError(f"Unexpected or altered published metric row: {key}")
        next_offset = data["next_offset"]
        if next_offset is not None and (not rows or next_offset != offset + len(rows)):
            raise ValueError("Malformed dictionary pagination")
        offset = next_offset
    if expected:
        raise ValueError(f"Publication omitted {len(expected)} snapshot entries")

    declarations = Counter()
    # These exact codes cover valid, ambiguous, conflicting and unresolved scope cases.
    for metric in ("11012001", "13052001", "00002026", "00001001"):
        data = await call("search_gateway_metric_bindings", {"query": metric})
        rows = data["declarations"]["rows"]
        if not rows or data["declarations"]["revision"] != revision:
            raise ValueError(f"Missing metric declarations or stale revision: {metric}")
        for row in rows:
            status = row["binding_status"]
            if row["metric_id"] != metric or row["requested_window_verified"]:
                raise ValueError(f"Unexpected metric identity or window verification: {metric}")
            if row["native_preflight"] and status not in {"source_scope_window_not_verified", "source_scope_window_not_verified_with_table_mismatch"}:
                raise ValueError(f"Unsafe preflight on a declaration with a scope gap: {metric}")
            declarations[status] += 1
        if metric == "13052001" and not any(
            entry.get("resolution", {}).get("arguments", {}).get("metric_id") == metric
            for entry in data["rows"] if entry.get("resolution")
        ):
            raise ValueError("Missing independently verified wide-table resolution")
    cases_checked = 0
    case_table_links_checked = 0
    if business_evidence is not None:
        cases = json.loads(business_evidence.read_text(encoding="utf-8"))
        for case, expected_case in sorted(cases.items()):
            data = await call("search_gateway_metric_bindings", {"query": case})
            if data["historical_evidence"] != [expected_case]:
                raise ValueError(f"Historical acceptance evidence changed in publication: {case}")
            if check_business_tables:
                exact_tables = {table for table in expected_case["table_mentions"]
                                if table != "SG_META_TABLE" and not table.endswith("_")}
                links = {row["table"]: row for row in data["structured_tables"]}
                if links.keys() != exact_tables or len(links) != len(data["structured_tables"]):
                    raise ValueError(f"Unexpected table inventory for business case: {case}")
                for table, link in links.items():
                    if link["case"] != case or link["requested_window_verified"]:
                        raise ValueError(f"Incorrect business evidence scope: {case}, {table}")
                    action = link["navigation"]
                    if table in national_tables:
                        if link["status"] != "listed_in_catalog_snapshot" or action != {
                            "tool": "search_gateway_national_catalog",
                            "arguments": {"kind": "fields", "table": table, "expected_revision": revision},
                        }:
                            raise ValueError(f"Invalid field navigation: {case}, {table}")
                    elif link["status"] != "not_listed_in_catalog_snapshot" or action is not None:
                        raise ValueError(f"Table reference exceeds source snapshot: {case}, {table}")
                    case_table_links_checked += 1
            cases_checked += 1

    return {
        "business_cases_compared": cases_checked,
        "business_case_table_links_checked": case_table_links_checked,
        "instance_id": instance, "dictionary_revision": revision,
        "metric_rows_compared": original_count, "pages": request_count,
        "representative_preflight_statuses": dict(declarations),
    }


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connection", type=Path)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--business-evidence", type=Path)
    parser.add_argument("--check-business-tables", action="store_true")
    args = parser.parse_args()
    config = json.loads(args.connection.read_text(encoding="utf-8"))
    async with connect_mcp_provider(config["url"], headers=config.get("headers"), timeout=15) as owner:
        print(json.dumps(await verify(owner.session, args.snapshot, args.business_evidence,
                                      args.check_business_tables), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
