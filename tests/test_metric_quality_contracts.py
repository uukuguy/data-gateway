import json
from copy import deepcopy

import pytest

from data_gateway.progressive_discovery import Snapshot
from data_gateway.registered_contracts import RegisteredContracts
from data_gateway.service import Gateway
from data_gateway.toolset_management import ToolsetManagement
from scripts.check_metric_contracts import TOOLS, verify


@pytest.fixture(scope="module")
def contracts(tmp_path_factory):
    root = tmp_path_factory.mktemp("quality")
    config = root / "gateway.json"
    (root / "data.sqlite").touch()
    settings = {"driver": "sqlite", "schemas": ["main"], "source_id": "fixture"}
    config.write_text(
        json.dumps(
            {
                "data_backend": "database",
                "limits": {"cache_path": "cache.sqlite"},
                "database": dict(settings, data_path="data.sqlite"),
                "database_series": [
                    dict(
                        id="power",
                        table_pattern="main.H_{year}",
                        value_columns=["V00"],
                        sample_seconds=60,
                        bucket_seconds=60,
                    )
                ],
                "metadata_database": dict(settings, metadata_path="data.sqlite"),
            }
        )
    )
    manager = ToolsetManagement(Gateway.from_file(config), root / "state")
    service = RegisteredContracts(manager.runtime, [])
    snap = Snapshot(service, {"instance_id": "fixture"}, "test")
    rows = {}
    for entry in snap.entries.values():
        name = entry["name"]
        if name in TOOLS:
            sections = snap.bodies[entry["tool_key"]]
            for section in ("usage", "complete"):
                classic = service.describe(
                    tool_name=name, section=section, expected_revision=service.revision
                )
                assert classic["usage"] == sections[section]["usage"]
            rows[name] = (entry, sections)
    return rows


def test_classic_and_progressive_sample_quality(contracts):
    verify(contracts)


@pytest.mark.parametrize("name", TOOLS)
def test_usage_and_complete_cannot_agree_on_wrong_missing_semantics(contracts, name):
    rows = deepcopy(contracts)
    for section in ("usage", "complete"):
        usage = rows[name][1][section]["usage"]
        if name == "get_business_object":
            usage["station_check"]["recovery"] = "unknown"
        elif "sample_quality" in usage:
            usage["sample_quality"]["missing_points"] = "unknown"
        else:
            usage["discovery_revision"] = "unknown"
    with pytest.raises(AssertionError):
        verify(rows)


def test_usage_cannot_replace_unknown_coverage_with_no_records(contracts):
    rows = deepcopy(contracts)
    for name in ("get_metric_coverage_report", "list_metric_coverage_index"):
        for section in ("usage", "complete"):
            rules = rows[name][1][section]["usage"]["sample_quality"]
            rules["sample_status"].pop("unverified")
    with pytest.raises(AssertionError):
        verify(rows)


def test_daily_recovery_requires_explicit_rediscovery(contracts):
    rows = deepcopy(contracts)
    for section in ("usage", "complete"):
        usage = rows["get_metric_coverage_report"][1][section]["usage"]
        usage["sample_quality"]["incomplete_windows"]["rediscover_metric"] = "repeat"
    with pytest.raises(AssertionError):
        verify(rows)


def test_series_cannot_recommend_only_rechecking_rounded_extrema(contracts):
    rows = deepcopy(contracts)
    for name in ("query_object_series", "query_database_series"):
        for section in ("usage", "complete"):
            rules = rows[name][1][section]["usage"]["sample_quality"]
            rules["decimal_verification"] = "仅复核已返回时刻的 source_value"
    with pytest.raises(AssertionError):
        verify(rows)


def test_series_cannot_sum_days_across_clipped_buckets(contracts):
    rows = deepcopy(contracts)
    for name in ("query_object_series", "query_database_series"):
        for section in ("usage", "complete"):
            rules = rows[name][1][section]["usage"]["split_days"]
            rules["merge_day_buckets"] = "直接累加分段 above_days"
    with pytest.raises(AssertionError):
        verify(rows)


@pytest.mark.parametrize(
    "field",
    [
        "rule",
        "identity",
        "revision",
        "indices",
        "exact",
        "recovery",
        "empty_common",
        "example",
    ],
)
def test_alignment_cannot_publish_incomplete_merge_rules(contracts, field):
    rows = deepcopy(contracts)
    entry, sections = rows["align_object_metrics"]
    for section in ("usage", "complete"):
        split = sections[section]["usage"]["split_alignment"]
        if field == "example":
            # A missing fourth bucket must not shift the second window left.
            split["example"]["merged_complete_bin_indices"] = list(range(6))
        else:
            split[field] = "unknown"
    if field == "rule":
        entry["capability"]["semantics"]["composition_constraints"][-1] = "unknown"
    with pytest.raises(AssertionError):
        verify(rows)
