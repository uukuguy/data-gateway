import asyncio
import json
import sqlite3

import pytest

from data_gateway.service import Gateway
from scripts.capstone_year_boundary import (
    MINUTE_FIELDS,
    boundary_rows,
    check_origins,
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
    ref = dict(object_ref=dict(object_id="o"), measurement_id="m")

    async def query(tool, metric_ref, return_packet, partial, **kwargs):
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
                    query, ref, db, tables, ["s"], None, previous_hour_present=present
                )
            )
            assert report["received_minutes"] == (10 if present else 5)
            assert report["unobserved_minutes"] == (0 if present else 5)
            assert report["null_minutes"] == 1
            assert report["clipped_cache_status"] == (
                "hit" if present else "partial_hit"
            )
            assert report["empty_minutes_refetched_per_query"] == (0 if present else 5)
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
