"""Verify time alignment via Capstone against a fixed local SQLite copy."""

import asyncio
from datetime import datetime, timedelta
import json
import math

from scripts.check_capstone_metrics import START, reference
from scripts.check_capstone_regions import ROOT, POLICY, DataGatewayMcp, binding, load


def verify_alignment(data, width, queries, expected):
    assert data["bin_seconds"] == width and len(data["series"]) == len(queries)
    assert data["cross_source_filling_performed"] is False
    assert data["interpolation_performed"] is False
    count = 300 // width
    coverage = data["common_coverage"]
    assert coverage["total_bins"] == count
    assert coverage["complete_bin_indices"] == list(range(count))
    refs = set()
    for item, query in zip(data["series"], queries, strict=True):
        assert item["metric_ref"] == query["metric_ref"]
        assert item["source_id"] == query["source_id"]
        assert item["source_status"] == "ok" and not item["gaps"]
        assert item["unit"] == "MW" and item["sample_seconds"] == 60
        trace = item["provenance"]
        metric = query["metric_ref"]["measurement_id"]
        source = query["source_id"]
        assert (
            trace["source_instance"]
            == query["metric_ref"]["object_ref"]["source_instance"]
        )
        assert trace["source_id"] == source and trace["source_selection"] == "explicit"
        assert (
            trace["source_measurement_id"] == metric
            and trace["database_driver"] == "sqlite"
        )
        refs.add(trace["data_ref"])
        values = expected[metric][source]
        assert len(item["bins"]) == count
        for index, row in enumerate(item["bins"]):
            start = START + timedelta(seconds=width * index)
            assert datetime.fromisoformat(row["start_time"]) == start
            assert datetime.fromisoformat(row["end_time"]) == start + timedelta(
                seconds=width
            )
            step = width // 60
            part = values[index * step : (index + 1) * step]
            assert row["complete"] and row["valid_points"] == row[
                "expected_points"
            ] == len(part)
            assert all(
                row[key] == 0
                for key in (
                    "missing_points",
                    "invalid_points",
                    "duplicate_records",
                    "conflicting_points",
                    "off_grid_points",
                )
            )
            assert row["min"] == float(min(part)) and row["max"] == float(max(part))
            assert math.isclose(
                row["mean"], float(sum(part) / len(part)), rel_tol=1e-12
            )
    assert len(refs) == len(queries)
    return refs


async def evaluate():
    path = ROOT / "runtime/connections/local-integration.json"
    assert load(path)["url"] == "http://127.0.0.1:18001/mcp"
    original = binding()
    client = DataGatewayMcp(path, POLICY)
    catalog = await client.prepare()
    assert "progressive" in catalog
    assert catalog["instance"]["instance_id"] == "3db5bb96-2c27-4d97-8584-346bc4a18656"

    async def call(name, /, reject=None, **args):
        reply = await client.call("data_gateway_" + name, args, catalog)
        packet = reply["structuredContent"]
        if reject:
            assert packet["status"] == "error" and not packet.get("data")
            assert packet["gaps"][0]["reason"] == reject
            return
        assert not reply.get("isError") and packet["status"] == "ok", name
        return packet["data"]

    found = await call("find_business_objects", object_type="grid", name="北京电网")
    (obj,) = found["objects"]
    ref = obj["object_ref"]
    window = dict(
        start_time=START.isoformat(),
        end_time=(START + timedelta(minutes=5)).isoformat(),
    )
    queries, expected = [], {}
    for metric in ("11012001", "11022001"):
        grid, unit, readings = reference(metric)
        assert ref == dict(
            object_id=grid, object_type="grid", source_instance=original[1]
        )
        definitions = await call(
            "list_object_metrics", object_ref=ref, measurement_id=metric
        )
        (definition,) = definitions["metrics"]
        assert not definition["obsolete"] and definition["unit"] == unit
        (minute,) = [
            o for o in definition["query_options"] if o["sample_seconds"] == 60
        ]
        selected = minute["metric_ref"]
        assert selected["object_ref"] == ref and selected["measurement_id"] == metric
        sources = await call("discover_metric_sources", metric_ref=selected, **window)
        assert sources["scan_complete"] and not sources["missing_tables"]
        assert {s["source_id"] for s in sources["sources"]} == set(readings)
        expected[metric] = readings
        queries.extend(
            dict(metric_ref=selected, source_id=s["source_id"])
            for s in sources["sources"]
        )
    assert len(queries) == 4
    stale = dict(
        queries[-1], metric_ref=dict(queries[-1]["metric_ref"], revision="stale")
    )
    await call(
        "align_object_metrics",
        queries=queries[:-1] + [stale],
        bin_seconds=60,
        reject="metric_revision_changed",
        **window,
    )
    await call(
        "align_object_metrics",
        queries=queries,
        bin_seconds=30,
        reject="invalid_arguments",
        **window,
    )
    refs = []
    for width in (60, 300):
        data = await call(
            "align_object_metrics", queries=queries, bin_seconds=width, **window
        )
        refs.append(verify_alignment(data, width, queries, expected))
    assert refs[0] == refs[1] and binding() == original
    return dict(
        scope="local_sqlite_copy",
        snapshot=original[2],
        model_called=False,
        metrics=len(expected),
        independent_series=len(queries),
        points_checked=20,
        complete_bins_by_width_seconds={"60": 5, "300": 1},
        distinct_stable_references=len(refs[0]),
        stale_metric_rejected=True,
        upsampling_rejected=True,
        interpolation_performed=False,
        cross_source_filling_performed=False,
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions for acceptance")
    print(json.dumps(asyncio.run(evaluate()), ensure_ascii=False, indent=2))
