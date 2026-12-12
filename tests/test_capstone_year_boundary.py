import asyncio
import json
import sqlite3

import pytest

from data_gateway.service import Gateway
from data_gateway.database.series import read_series
from data_gateway.contracts import DatabaseSeriesMapping
from scripts.capstone_year_boundary import (
    MINUTE_FIELDS,
    boundary_rows,
    check_origins,
    verify_boundary_discovery,
    verify_year_boundary,
)


@pytest.mark.parametrize("present", [True, False])
def test_year_boundary_uses_both_partitions_and_keeps_missing_minutes(
    tmp_path, present
):
    db = sqlite3.connect(tmp_path / "data.sqlite")
    tables = ["t_a", "t_b"]
    for table, stamp in zip(
        tables, ["2024-12-31 23:00:00", "2025-01-01 00:00:00.000000"], strict=True
    ):
        columns = ",".join(f"{field} TEXT" for field in MINUTE_FIELDS)
        db.execute(
            f"CREATE TABLE {table}(ID TEXT,MEAS_TYPE TEXT,DATASOURCE_ID TEXT,CREATE_TIME TIMESTAMP,{columns})"
        )
        if table == "t_a" and not present:
            continue
        values = list(range(60))
        if table == "t_b":
            values[1] = None
        db.execute(
            f"INSERT INTO {table} VALUES ({','.join(['?'] * 64)})",
            ["o", "m", "s", stamp, *values],
        )
    for table, year in zip(tables, [2024, 2025], strict=True):
        db.execute(
            f"CREATE TABLE H_{year}(ID TEXT,MEAS_TYPE TEXT,DATASOURCE_ID TEXT,CREATE_TIME TIMESTAMP,{columns})"
        )
        db.execute(f"INSERT INTO H_{year} SELECT * FROM {table}")
    db.commit()
    config = tmp_path / "gateway.json"
    config.write_text(
        json.dumps(
            dict(
                data_backend="database",
                database=dict(
                    driver="sqlite",
                    data_path="data.sqlite",
                    schemas=["main"],
                    source_id="fixture",
                ),
                database_series=[
                    dict(
                        id="power",
                        table_pattern="main.H_{year}",
                        value_columns=MINUTE_FIELDS,
                        sample_seconds=60,
                        bucket_seconds=3600,
                    )
                ],
                limits=dict(cache_path="stats.sqlite"),
            )
        )
    )
    gateway = Gateway.from_file(config)
    ref = dict(object_ref=dict(object_id="o"), measurement_id="m", revision="fixture")
    mapping = DatabaseSeriesMapping.model_validate(
        json.loads(config.read_text())["database_series"][0]
    )

    async def query(tool, metric_ref, return_packet=False, partial=None, **kwargs):
        if tool == "discover_metric_sources":
            assert metric_ref == ref
            data = read_series(
                gateway.database, mapping, "o", "m", discover_sources=True, **kwargs
            )
            return dict(data, source_revision=ref["revision"])
        assert tool == "query_object_series" and metric_ref == ref and return_packet
        packet = gateway.query_database_series("power", "o", "m", **kwargs)
        assert packet["status"] == ("partial" if partial else "ok"), packet.get("gaps")
        if partial:
            assert packet["gaps"][0]["reason"] == partial
        return packet

    try:
        for _ in range(2):
            report = asyncio.run(
                verify_year_boundary(
                    query,
                    ref,
                    db,
                    tables,
                    ["s"],
                    None,
                    table_prefix="main.H_",
                    previous_hour_present=present,
                )
            )
            assert report["received_minutes"] == (10 if present else 5)
            assert report["unobserved_minutes"] == (0 if present else 5)
            assert report["null_minutes"] == 1
            assert report["discovery"] == dict(
                reported_sources=1,
                previous_year_sources=int(present),
                new_year_sources=1,
            )
            assert report["clipped_cache_status"] == (
                "hit" if present else "partial_hit"
            )
            assert report["empty_minutes_refetched_per_query"] == (0 if present else 5)
        rows = boundary_rows(db, tables, ref, ["s"], present)
        for defect in (
            "revision",
            "tables",
            "first_time",
            "missing_points",
            "longest_invalid_run_points",
            "valid_ratio",
        ):

            async def changed(tool, **args):
                data = await query(tool, **args)
                (source,) = data["sources"]
                if defect == "revision":
                    data["source_revision"] = "stale"
                elif defect == "tables":
                    source["tables"] = ["main.H_2024"]
                elif defect == "first_time":
                    source["first_time"] = source["last_time"]
                else:
                    source["coverage"][defect] += 1
                return data

            with pytest.raises(AssertionError):
                asyncio.run(verify_boundary_discovery(changed, ref, rows, "main.H_"))
        db.execute("INSERT INTO t_b SELECT * FROM t_b")
        with pytest.raises(AssertionError):
            boundary_rows(db, tables, ref, ["s"], present)
        db.execute("DELETE FROM t_b WHERE rowid=2")
        db.execute("UPDATE t_b SET CREATE_TIME='2025-01-01 00:00:00.000001'")
        with pytest.raises(AssertionError):
            boundary_rows(db, tables, ref, ["s"], present)
    finally:
        db.close()


@pytest.mark.parametrize(
    "change",
    [
        dict(start="00"),
        dict(end="16"),
        dict(acquired_at="later"),
        dict(source_query_id="other"),
        dict(reused=False),
    ],
)
def test_cached_year_boundary_rejects_mismatched_origins(change):
    seed = dict(
        start="01", end="15", acquired_at="first", source_query_id="parent", stored=True
    )
    clipped = dict(seed, start="02", end="14", reused=True)
    check_origins([seed], [clipped])
    with pytest.raises(AssertionError):
        check_origins([seed], [{**clipped, **change}])


@pytest.mark.parametrize(
    "defect", ["filled", "null", "common", "shifted", "duplicates", "swapped", "flags"]
)
def test_asymmetric_cross_year_gaps_are_not_interchangeable(defect):
    from grid_database.domain.metric_alignment import align_points
    from scripts.capstone_alignment_evidence import check_bins
    from scripts.capstone_bucket_evidence import ABSENT, MINUTE
    from scripts.capstone_year_boundary import BOUNDARY

    start = BOUNDARY - 2 * MINUTE
    samples = [[0, ABSENT, 2, None], [ABSENT, 7, 8, 9]]
    reasons = ["insufficient_coverage"] * 2
    queries = [dict(metric_ref={"id": "sample"}, source_id=key) for key in ("a", "b")]
    items = []
    for query, values in zip(queries, samples, strict=True):
        points = [
            dict(time=(start + i * MINUTE).isoformat(), value=v, valid=v is not None)
            for i, v in enumerate(values)
            if v is not ABSENT
        ]
        bins = align_points(
            points, start.isoformat(), (start + 4 * MINUTE).isoformat(), 60, 60
        )
        items.append(
            dict(
                **query,
                bins=bins,
                sample_seconds=60,
                source_status="partial",
                gaps=[dict(reason="insufficient_coverage")],
            )
        )
    data = dict(
        series=items,
        bin_seconds=60,
        cross_source_filling_performed=False,
        interpolation_performed=False,
        common_coverage=dict(total_bins=4, complete_bin_indices=[2]),
    )

    def verify():
        return check_bins(data, queries, samples, reasons, start=start, size=4)

    assert verify() == 1
    a, b = (item["bins"] for item in items)
    if defect == "filled":
        a[1] = b[1].copy()
    elif defect == "null":
        a[3].update(missing_points=1, invalid_points=0)
    elif defect == "common":
        data["common_coverage"]["complete_bin_indices"] = [1]
    elif defect == "shifted":
        a[2]["start_time"] = a[1]["start_time"]
    elif defect == "duplicates":
        b[2]["duplicate_records"] = 1
    elif defect == "swapped":
        a[2], b[2] = b[2], a[2]
    else:
        data["cross_source_filling_performed"] = True
    with pytest.raises(AssertionError):
        verify()
