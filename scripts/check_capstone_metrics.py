"""Compare local Capstone measurements with the SQLite business copy, emitting no samples."""

import argparse
import asyncio
from datetime import datetime, timedelta
from decimal import Decimal
import json
import math
import re

from scripts.check_capstone_regions import (
    ROOT,
    POLICY,
    DataGatewayMcp,
    binding,
    load,
    readonly,
)

START = datetime.fromisoformat("2025-06-01T00:00:00+08:00")
MEASUREMENT = "11012001"


def reference(measurement=MEASUREMENT):
    """Read five minute slots directly, independently of the gateway decoder."""
    with readonly("metadata.sqlite") as meta, readonly("data.sqlite") as data:

        def table(name, storage):
            (physical,) = meta.execute(
                "SELECT physical_name FROM _dg_tables WHERE source_schema='SG_DATACENTER' "
                "AND source_table=? AND storage=?",
                (name, storage),
            ).fetchone()
            assert re.fullmatch(r"t_[0-9a-f]+", physical)
            return physical

        grids = table("SG_CON_PWRGRID_B", "data")
        measures = table("SG_SYS_MEAS_B", "metadata")
        units = table("SG_DIC_MEASTYPE", "metadata")
        hourly = table("SG_CON_PWRGRID_H1_MEA_2025", "data")
        ((grid,),) = data.execute(
            f"SELECT ID FROM {grids} WHERE NAME=?", ("北京电网",)
        ).fetchall()
        ((kind,),) = meta.execute(
            f"SELECT MEAS_TYPE FROM {measures} WHERE OBJ_ID=? AND MEAS_ID=?",
            ("0101", measurement),
        ).fetchall()
        ((unit,),) = meta.execute(
            f"SELECT DIMENSION FROM {units} WHERE CODE=?", (kind,)
        ).fetchall()
        assert unit == "MW"
        rows = data.execute(
            f"SELECT DATASOURCE_ID,V00,V01,V02,V03,V04 FROM {hourly} "
            "WHERE ID=? AND MEAS_TYPE=? AND CREATE_TIME=?",
            (grid, measurement, START.strftime("%Y-%m-%d %H:00:00.000000")),
        ).fetchall()
        assert len(rows) == len({row[0] for row in rows}) == 2
        assert all(all(value is not None for value in row) for row in rows)
        return (
            grid,
            unit,
            {source: [Decimal(str(v)) for v in values] for source, *values in rows},
        )


def verify_samples(points, source, values):
    assert len(points) == len(values) == 5
    for i, (point, expected) in enumerate(zip(points, values)):
        assert point["source_id"] == source and point["valid"] is True
        assert datetime.fromisoformat(point["time"]) == START + timedelta(minutes=i)
        assert Decimal(point["source_value"]) == expected
        assert float(expected) == point["value"]


def verify_statistics(result, values):
    assert result["status"] == "ok" and result["calculation"]["coverage"] == "complete"
    stats = result["data"]
    assert stats["count"] == len(values)
    assert math.isclose(stats["mean"], float(sum(values) / len(values)), rel_tol=1e-12)
    for name, operation in (("min", min), ("max", max)):
        expected = operation(values)
        assert stats[name]["value"] == float(expected)
        assert datetime.fromisoformat(stats[name]["time"]) == START + timedelta(
            minutes=values.index(expected)
        )


async def evaluate(*, audit=False):
    path = ROOT / "runtime/connections/local-integration.json"
    assert load(path)["url"] == "http://127.0.0.1:18001/mcp"
    original = binding()
    grid, unit, readings = reference()
    client = DataGatewayMcp(path, POLICY)
    catalog = await client.prepare()
    assert "progressive" in catalog
    assert catalog["instance"]["instance_id"] == "3db5bb96-2c27-4d97-8584-346bc4a18656"
    calls = []
    if audit:
        from uuid import uuid4
        from capstone_agent.gateway_diagnostics import attempt_diagnostics
        from scripts.agent_execution_audit import ExecutionAudit

        execution = ExecutionAudit(attempt_diagnostics(uuid4().hex))

    async def call(tool, reject=None, **args):
        if audit:
            reply = await execution.call(client, tool, args, catalog)
        else:
            reply = await client.call("data_gateway_" + tool, args, catalog)
        packet = reply["structuredContent"]
        if reject:
            assert packet["status"] == "error" and not packet.get("data")
            assert packet["gaps"][0]["reason"] == reject, packet["gaps"][0]["reason"]
        else:
            assert not reply.get("isError") and packet["status"] == "ok", (
                tool,
                packet["status"],
            )
            provenance = packet["provenance"]
            assert (
                provenance["database_driver"] == "sqlite"
                and provenance["source_instance"] == original[1]
            )
        calls.append(dict(tool=tool, outcome=reject or "ok"))
        return packet

    found = await call("find_business_objects", object_type="grid", name="北京电网")
    (obj,) = found["data"]["objects"]
    ref = obj["object_ref"]
    assert ref == dict(object_id=grid, source_instance=original[1], object_type="grid")
    definitions = await call(
        "list_object_metrics", object_ref=ref, measurement_id=MEASUREMENT
    )
    (metric,) = definitions["data"]["metrics"]
    assert (
        not metric["obsolete"]
        and not metric["window_data_verified"]
        and metric["unit"] == unit
    )
    (minute,) = [o for o in metric["query_options"] if o["sample_seconds"] == 60]
    metric_ref = minute["metric_ref"]
    assert (
        metric_ref["object_ref"] == ref and metric_ref["measurement_id"] == MEASUREMENT
    )
    assert metric_ref["revision"] == definitions["data"]["definition_revision"]
    window = dict(
        start_time=START.isoformat(),
        end_time=(START + timedelta(minutes=5)).isoformat(),
    )
    await call(
        "discover_metric_sources",
        metric_ref=dict(metric_ref, revision="stale"),
        reject="metric_revision_changed",
        **window,
    )
    args = dict(metric_ref=metric_ref, **window)
    discovered = (await call("discover_metric_sources", **args))["data"]
    assert discovered["scan_complete"] and not discovered["missing_tables"]
    assert len(discovered["sources"]) == len(readings)
    assert {s["source_id"] for s in discovered["sources"]} == set(readings)
    await call("query_object_series", reject="ambiguous_data_source", **args)
    refs = set()
    for source in discovered["sources"]:
        coverage = source["coverage"]
        assert coverage["complete"] and not coverage["cross_source_filling_performed"]
        assert coverage["valid_points"] == source["non_null_records"] == 5
        key = source["source_id"]
        values = readings[key]
        raw = await call("query_object_series", source_id=key, **args)
        assert raw["data"]["unit"] == unit
        verify_samples(raw["data"]["points"], key, values)
        refs.add(raw["data"]["data_ref"])
        aggregate = await call(
            "query_object_series",
            source_id=key,
            statistics=["min", "max", "mean", "count"],
            cache_mode="bypass",
            **args,
        )
        (item,) = aggregate["data"]
        result = item["result"]
        verify_statistics(result, values)
        for response in (raw, aggregate, result):
            p = response["provenance"]
            assert p["source_selection"] == "explicit" and p["source_id"] == key
            assert p["unit"] == unit and p["source_sample_seconds"] == 60
            assert (
                p["source_object_id"] == grid
                and p["source_measurement_id"] == MEASUREMENT
            )
            assert p["metadata_semantics_verified"] is True
        assert result["provenance"]["data_ref"] == raw["data"]["data_ref"]
    assert len(refs) == 2 and binding() == original
    report = dict(
        scope="local_sqlite_copy",
        model_called=False,
        snapshot=original[2],
        source_count=len(readings),
        points_per_source=5,
        sample_seconds=60,
        unit=unit,
        timestamps_and_values_match=True,
        separate_source_references=True,
        statistics_checked=["count", "mean", "min", "max", "extrema_times"],
        energy_conversion_performed=False,
        calls=calls,
    )
    if audit:
        report["execution"] = execution.verify_file(
            ROOT / "runtime/integration/service/diagnostics/calls.jsonl"
        )
        reads = report["execution"]["read_spans_by_call"]
        for call_info, count in zip(calls, reads, strict=True):
            if call_info["outcome"] == "metric_revision_changed":
                assert count == 0
        report["execution"]["verified_source_references"] = len(refs)
    return report


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions for acceptance")
    parser = argparse.ArgumentParser()
    parser.add_argument("--audit", action="store_true")
    print(
        json.dumps(
            asyncio.run(evaluate(audit=parser.parse_args().audit)),
            ensure_ascii=False,
            indent=2,
        )
    )
