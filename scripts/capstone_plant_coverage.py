"""Read-only plant-level evidence for the local business copy. No generator inference."""

from datetime import datetime, timedelta
from decimal import Decimal
import re

from scripts.capstone_equipment_evidence import reference
from scripts.capstone_region_evidence import execute

MEASURE = "30022001"
TABLE = "SG_DATACENTER.SG_CON_PLANT_H1_MEA_"
WINDOWS = (
    "2025-04-16T09:00:00+08:00",
    "2025-05-02T02:00:00+08:00",
    "2025-06-01T00:00:00+08:00",
)


def window(start):
    return dict(
        start_time=start.isoformat(),
        end_time=(start + timedelta(minutes=5)).isoformat(),
    )


async def inventory(call, sites, meta, db, year):
    table = TABLE + str(year)
    ((physical,),) = meta.execute(
        "SELECT physical_name FROM _dg_tables WHERE source_schema=? AND source_table=? AND storage='data'",
        table.split("."),
    ).fetchall()
    assert re.fullmatch("t_[a-f0-9]+", physical)
    marks = ",".join("?" for _ in sites)
    expected = db.execute(
        f"SELECT ID,MEAS_TYPE,COUNT(*),COUNT(DISTINCT DATASOURCE_ID) FROM {physical} "
        f"WHERE ID IN ({marks}) GROUP BY ID,MEAS_TYPE",
        sorted(sites),
    ).fetchall()
    request = dict(
        table=table,
        group_by=["t.ID", "t.MEAS_TYPE"],
        filters=[dict(field="t.ID", op="in", value=sorted(sites))],
        aggregates=[
            {"op": "count", "field": "*", "as": "records"},
            {"op": "count_distinct", "field": "t.DATASOURCE_ID", "as": "origins"},
        ],
        limit=1000,
    )
    rows = await execute(call, request, require_index=True)
    actual = [(r["t.ID"], r["t.MEAS_TYPE"], r["records"], r["origins"]) for r in rows]
    if sorted(actual) != sorted(expected):
        raise ValueError("annual site, metric or source count differs")
    ((site, code, count, origins),) = actual
    assert site in sites and code == MEASURE and count > 0 and origins == 2
    return site, physical


def compare_sources(data, readings):
    if data["scan_complete"] is not True or data["missing_tables"]:
        raise ValueError("scan incomplete")
    sources = {s["source_id"]: s for s in data["sources"]}
    if len(sources) != len(data["sources"]) or sources.keys() != readings.keys():
        raise ValueError("missing, duplicate or unexpected source")
    counts = []
    for key, values in readings.items():
        source = sources[key]
        valid = sum(x is not None for x in values)
        assert len(values) == source["sample_records"] == 5
        assert valid == source["non_null_records"]
        cov = source["coverage"]
        assert cov["expected_points"] == cov["unique_observed_points"] == 5
        assert cov["valid_points"] == valid and cov["null_points"] == 5 - valid
        assert cov["complete"] is (valid == 5)
        assert cov["cross_source_filling_performed"] is False
        assert all(
            cov[k] == 0
            for k in (
                "missing_points",
                "duplicate_records",
                "conflicting_points",
                "off_grid_points",
            )
        )
        counts.append(valid)
    return sorted(counts)


async def check_plants(call, gateway, source, grids, units, meta, db):
    owners = reference(meta, db, units)
    assert all(kind == "plant" and grid in grids for kind, _, grid in owners.values())
    sites = {site for _, site, _ in owners.values()}
    assert len(sites) == 51
    first, _ = await inventory(call, sites, meta, db, 2024)
    site, physical = await inventory(call, sites, meta, db, 2025)
    assert site == first

    async def metric(key):
        obj = dict(source_instance=source, object_type="plant", object_id=key)
        args = dict(object_ref=obj, measurement_id=MEASURE)
        native = await call("epri-catalog", "list_object_metrics", **args)
        mapped = await gateway("list_object_metrics", **args)
        for page in (native, mapped):
            assert page["object"]["object_ref"] == obj and page["next_offset"] is None
            (item,) = page["metrics"]
            assert item["source_evidence"]["key"] == {
                "OBJ_ID": "0111",
                "MEAS_ID": MEASURE,
            }
            assert (
                item["unit"] == "MW"
                and not item["obsolete"]
                and not item["window_data_verified"]
            )
        (choice,) = [x for x in item["query_options"] if x["sample_seconds"] == 60]
        assert choice["metric_ref"]["object_ref"] == obj
        return choice["metric_ref"]

    ref = await metric(site)

    async def unavailable(reason, **args):
        await gateway("query_object_series", unavailable=reason, **args)
        await gateway(
            "query_object_series",
            unavailable=reason,
            statistics=["count"],
            cache_mode="bypass",
            **args,
        )

    counts = []
    empty_origins = set()
    for stamp in WINDOWS:
        start = datetime.fromisoformat(stamp)
        rows = db.execute(
            f"SELECT DATASOURCE_ID,V00,V01,V02,V03,V04 FROM {physical} "
            "WHERE ID=? AND MEAS_TYPE=? AND CREATE_TIME=?",
            (site, MEASURE, start.strftime("%Y-%m-%d %H:00:00")),
        ).fetchall()
        readings = {k: v for k, *v in rows}
        assert len(rows) == len(readings) == 2
        args = dict(metric_ref=ref, **window(start))
        data = await gateway("discover_metric_sources", **args)
        counts.append(compare_sources(data, readings))
        for key, values in readings.items():
            if all(x is None for x in values):
                await unavailable("no_valid_samples", source_id=key, **args)
                empty_origins.add(key)
                continue
            raw = await gateway("query_object_series", source_id=key, **args)
            assert raw["unit"] == "MW" and len(raw["points"]) == 5
            for i, (point, value) in enumerate(zip(raw["points"], values)):
                assert point["valid"] and point["source_id"] == key
                assert datetime.fromisoformat(point["time"]) == start + timedelta(
                    minutes=i
                )
                assert Decimal(point["source_value"]) == Decimal(str(value))
    assert counts == [[0, 5], [0, 5], [5, 5]] and len(empty_origins) == 2
    empty_ref = await metric(min(sites - {site}))
    empty = await gateway(
        "discover_metric_sources", metric_ref=empty_ref, **window(start)
    )
    assert compare_sources(empty, {}) == []
    await unavailable("no_records", metric_ref=empty_ref, **window(start))
    absent = window(start.replace(year=2026))
    await unavailable("missing_annual_partition", metric_ref=ref, **absent)
    missing = await gateway(
        "discover_metric_sources",
        metric_ref=ref,
        partial="missing_annual_partition",
        **absent,
    )
    assert missing["scan_complete"] is False and missing["missing_tables"] == [
        TABLE + "2026"
    ]
    report = await gateway(
        "get_metric_coverage_report",
        queries=[dict(metric_ref=ref)],
        cache_mode="bypass",
        partial="coverage_items_incomplete",
        **absent,
    )
    assert report["all_windows_queried"] is False
    (entry,) = report["items"]
    assert entry["result"]["status"] == "partial" and entry["result"]["data"] == missing
    return dict(
        plants=len(sites),
        years=[2024, 2025],
        plants_with_rows_each_year=1,
        same_plant_both_years=True,
        source_count=2,
        valid_minutes_per_source_sorted=counts,
        alternating_null_sources=True,
        raw_points_verified=20,
        empty_window_verified=True,
        missing_partition_partial=True,
        raw_and_statistics_gaps_verified=True,
        generator_coverage_verified=False,
    )
