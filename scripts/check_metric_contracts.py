"""Read only the local measurement contracts. Never emit connection details."""

import asyncio
import json
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from scripts.progressive_mcp_client import ProgressiveClient

TOOLS = (
    "get_business_object",
    "list_object_metrics",
    "get_metric_availability",
    "query_object_series",
    "query_database_series",
    "discover_metric_sources",
    "align_object_metrics",
    "get_metric_coverage_report",
    "list_metric_coverage_index",
)
ROOT = Path(__file__).resolve().parents[1]


async def inspect_contracts(client):
    entries = {}
    describe = None
    cursor = None
    while True:
        page = await client.catalog(
            view="tools", limit=50, **({"cursor": cursor} if cursor else {})
        )
        for item in page["items"]:
            if (
                item["name"] == "describe_gateway_contract"
                and item["provider_id"] is None
            ):
                describe = item
            if item["provider_id"] == "grid-default" and item["name"] in TOOLS:
                entries[item["name"]] = item
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert set(entries) == set(TOOLS)
    for entry in entries.values():
        await client.load([(entry, ["usage", "complete"])])
    rows = {
        name: (
            entry,
            client.cache[
                client.instance,
                client.view,
                entry["tool_key"],
                entry["tool_contract_revision"],
            ],
        )
        for name, entry in entries.items()
    }

    assert describe
    revision = None
    for name, (_, sections) in rows.items():
        args = dict(tool_name=name, section="usage")
        if revision is not None:
            args["expected_revision"] = revision
        reply = await client.call(describe, args)
        assert not reply.isError and reply.structuredContent["status"] == "ok"
        body = reply.structuredContent["data"]
        revision = revision or body["contract_revision"]
        assert revision and body["contract_revision"] == revision
        for field in ("usage", "capability_summary", "name", "provider_id"):
            assert body[field] == sections["usage"][field]
    return rows


async def read_local():
    config = json.loads(
        (ROOT / "runtime/connections/local-integration.json").read_text()
    )
    assert config["url"] == "http://127.0.0.1:18001/mcp"
    async with httpx.AsyncClient(
        headers=config["headers"], trust_env=False, timeout=45
    ) as http:
        async with streamable_http_client(config["url"], http_client=http) as (
            reader,
            writer,
            _,
        ):
            async with ClientSession(reader, writer) as session:
                return await inspect_contracts(
                    ProgressiveClient(session, await session.initialize())
                )


def verify_sections(name, entry, sections):
    full, short = sections["complete"], sections["usage"]
    assert full["name"] == short["name"] == name
    assert short["usage"] == full["usage"] and short["usage"]
    assert short["capability_summary"] == full["capability_summary"]
    assert not any(
        k.startswith(("usage", "capability_summary")) for k in short["truncated_fields"]
    )
    summary = entry["capability"]
    assert summary["semantics"]["purpose"] == full["description"]
    constraints = summary["semantics"]["composition_constraints"]
    assert constraints == full["capability_summary"]["composition_constraints"]
    if name == "get_business_object":
        rule = short["usage"]["station_check"]
        assert rule["status"] in constraints and rule["status"] in full["description"]
        assert all(
            word in rule["status"]
            for word in ("consistent", "conflict", "unverified", "partial")
        )
        assert "transformer_station_evidence" in rule["paths"]
        assert all(
            word in rule["recovery"]
            for word in (
                "winding_station_conflict",
                "winding_station_unverified",
                "source_changed",
            )
        )
        return
    if name in {
        "list_object_metrics",
        "get_metric_availability",
        "discover_metric_sources",
    }:
        rule = short["usage"]["discovery_revision"]
        assert rule in constraints and rule in full["description"]
        assert "source_changed" in rule and "metric_revision_changed" in rule
        if name == "list_object_metrics":
            assert "expected_definition_revision" in full["input_schema"]["properties"]
            assert (
                "data.definition_revision" in rule
                and "expected_definition_revision" in rule
            )
            return
        assert "data.source_revision" in rule and "metric_ref.revision" in rule
        assert "list_object_metrics" in rule
        if name == "get_metric_availability":
            bounds = short["usage"]["calendar_year_bounds"]
            assert bounds in constraints and bounds in full["description"]
            assert all(
                field in bounds
                for field in (
                    "calendar_year_bounds",
                    "leading_missing_slots",
                    "trailing_missing_slots",
                    "minimum_missing_slots",
                    "minimum_missing_record_slots",
                    "record_slots",
                    "null",
                )
            )
            return
    assert (
        "missing_points" in constraints[0]
        and "usage.sample_quality" in full["description"]
    )
    rules = short["usage"]["sample_quality"]
    if name in ("query_object_series", "query_database_series", "align_object_metrics"):
        assert "source_changed" in rules["source_revision"]
        assert "provenance.source_revision" in rules["source_revision"]
        assert any("source_changed" in constraint for constraint in constraints)
    if name in ("query_object_series", "query_database_series"):
        split_rules = short["usage"]["split_days"]
        split = split_rules["rule"]
        assert split in constraints and split in full["description"]
        assert all(
            word in split for word in ("above_days", "不能直接相加", "北京时间日期去重")
        )
        assert all(
            word in split_rules["merge_day_buckets"]
            for word in (
                "source_id",
                "source_revision",
                "threshold",
                "resolution=day",
                "window_start/window_end",
                "连续无重叠",
                "above_count",
                "count=0",
            )
        )
        comparison = rules["numeric_comparison"]
        assert comparison in constraints and comparison in full["description"]
        assert all(
            phrase in comparison
            for phrase in (
                "min/max",
                "float64",
                "并列取最早时刻",
                "above_count/above_days",
                "严格大于 threshold",
                "source_value",
            )
        )
        assert all(
            phrase in rules["decimal_verification"]
            for phrase in (
                "舍入",
                "省略 statistics",
                "source_id",
                "整窗",
                "十进制",
                "source_value",
            )
        )
    if name in ("get_metric_coverage_report", "list_metric_coverage_index"):
        identity = short["usage"]["observation_identity"]
        assert identity in constraints and identity in full["description"]
        assert "observation_ref" in identity and "index_ref" in identity
        daily = name == "get_metric_coverage_report"
        path = "data.items[]" if daily else "data.entries[]"
        assert path + ".assessment" in rules["result_path"]
        assert set(rules["sample_status"]) == {
            "complete",
            "incomplete",
            "no_records",
            "unverified",
        }
        assert "expected_points - unique_observed_points" in rules["missing_points"]
        assert (
            "all_windows_queried" if daily else "live_data_revalidated=false"
        ) in rules["freshness"]
        assert "assessment.sample_status" in constraints[0]
        assert "source_changed" in rules["source_revision"]
        assert "data.source_revision" in rules["source_revision"]
        assert any("source_changed" in constraint for constraint in constraints)
        if daily:
            publication = short["usage"]["publication"]
            assert publication in constraints and publication in full["description"]
            assert "cache_written" in publication and "index_written" in publication
            assert (
                "cache_storage" in publication
                and "memory" in publication
                and "独立读写" in publication
            )
            recovery = rules["incomplete_windows"]
            assert "query_index" in recovery["scope"]
            assert "list_object_metrics" in recovery["rediscover_metric"]
            assert set(recovery) == {
                "scope",
                "rediscover_metric",
                "split_window",
                "retry_window",
                "check_partition",
                "inspect_gaps",
            }
            assert "incomplete_windows" in constraints[1]
        else:
            recovery = short["usage"]["index_recovery"]
            assert recovery in constraints and recovery in full["description"]
            for reason in (
                "coverage_index_unavailable",
                "coverage_index_invalid",
                "coverage_index_not_configured",
            ):
                assert reason in recovery
            assert (
                "原参数重试该页" in recovery
                and "coverage_index_changed" in full["description"]
            )
    elif name == "discover_metric_sources":
        assert "expected_points - unique_observed_points" in rules["missing_points"]
        assert (
            "null_points" in rules["missing_points"]
            and "scan_complete" in rules["result_path"]
        )
    elif name == "align_object_metrics":
        assert (
            "expected_points - valid_points - invalid_points - conflicting_points"
            in rules["missing_points"]
        )
        assert "complete_bin_indices" in rules["complete"]
        split = short["usage"].get("split_alignment", {})
        hint = split.get("rule")
        assert hint and hint in constraints and hint in full["description"]
        assert "usage.split_alignment" in full["description"]
        for key, terms in {
            "rule": ("来源顺序", "source_revision", "total_bins", "不完整桶"),
            "identity": (
                "queries",
                "metric_ref",
                "source_id",
                "data.series",
                "bin_seconds",
                "连续无重叠",
            ),
            "revision": (
                "data.source_revision",
                "provenance.source_revision",
                "metric_ref.revision",
                "metric_revision_changed",
                "source_changed",
                "全部分段",
            ),
            "indices": (
                "complete_bin_indices",
                "从 0",
                "此前所有分段",
                "total_bins",
                "整窗",
            ),
            "exact": (
                "float64",
                "query_object_series",
                "source_value",
                "十进制",
                "相等",
            ),
            "recovery": ("回执", "正文", "新调用标识"),
            "empty_common": (
                "complete_bin_indices",
                "total_bins",
                "source_status",
                "gaps",
                "no_records",
                "no_valid_samples",
                "source_read_error",
                "缺测",
            ),
        }.items():
            assert all(term in split.get(key, "") for term in terms), key
        assert split["example"] == {
            "previous_total_bins": 4,
            "previous_complete_bin_indices": [0, 1, 2],
            "next_total_bins": 3,
            "next_complete_bin_indices": [0, 1, 2],
            "merged_complete_bin_indices": [0, 1, 2, 4, 5, 6],
        }
    else:
        assert "max(0, expected_points - valid_points)" in rules["missing_points"]
        assert "received_points - valid_points" in rules["invalid_points"]
        assert "received_points - off_grid_points" in rules["unobserved_points"]
        assert "calculation.coverage" in rules["partial_bucket"]
        assert "intervals_complete" in rules["cache"]
        assert (
            "no_records" in rules["statistics"]
            and "no_valid_samples" in rules["statistics"]
        )
    return rules


def verify(rows):
    assert set(rows) == set(TOOLS)
    rules = {n: verify_sections(n, *rows[n]) for n in TOOLS}
    assert rules["query_object_series"] == rules["query_database_series"]
    assert (
        rows["query_object_series"][1]["usage"]["usage"]["split_days"]
        == rows["query_database_series"][1]["usage"]["usage"]["split_days"]
    )
    for field in ("sample_status", "source_counts", "missing_points"):
        assert (
            rules["get_metric_coverage_report"][field]
            == rules["list_metric_coverage_index"][field]
        )


async def main():
    verify(await read_local())
    return dict(
        scope="local_mcp",
        classic_and_progressive_usage_match=True,
        tools=list(TOOLS),
        usage_matches_complete=True,
        summary_constraints_verified=True,
        section_fingerprints_verified=True,
        series_rules_match=True,
        series_numeric_comparison_verified=True,
        split_day_rules_verified=True,
        split_alignment_rules_verified=True,
        empty_alignment_segments_verified=True,
        report_and_index_rules_match=True,
        report_recovery_actions_verified=True,
        source_change_restart_verified=True,
        series_alignment_revision_rules_verified=True,
        discovery_revision_rules_verified=True,
        winding_station_rules_verified=True,
        calendar_year_bounds_verified=True,
        observation_identity_verified=True,
        publication_rules_verified=True,
        index_recovery_verified=True,
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions for acceptance")
    print(json.dumps(asyncio.run(main()), indent=2))
