"""Ensure unobserved dates never carry weight in cross-day plant means."""

from datetime import datetime

import pytest

from scripts.capstone_bucket_evidence import ABSENT
from scripts.capstone_plant_multiday import (
    DAY,
    ZONE,
    check_report,
    daily_weights,
    gap_windows,
)


def test_calendar_windows_cross_leap_day_and_stop_at_partition_end():
    start = datetime(2024, 2, 28)
    stamps = [start + i * DAY for i in (0, 2, 3)]
    assert list(gap_windows(stamps)) == [
        ("interior", start.replace(tzinfo=ZONE)),
        ("tail", datetime(2024, 3, 1, tzinfo=ZONE)),
    ]
    assert not list(gap_windows([datetime(2024, 12, 30), datetime(2024, 12, 31)]))


def test_short_day_and_full_day_have_unequal_weights():
    points = [
        dict(count=1440, mean=0),
        dict(count=0, mean=None),
        dict(count=60, mean=25),
    ]
    summary = dict(count=1500, mean=1)
    data = daily_weights(points, summary, (1500, 1))
    assert data["equal_day_mean_differs"] and data["valid_minutes"] == 1500
    for wrong in (12.5, 25 / 3, 1500 / 4320):
        with pytest.raises(AssertionError):
            daily_weights(points, dict(summary, mean=wrong), (1500, 1))
    points[1]["mean"] = 0
    with pytest.raises(AssertionError):
        daily_weights(points, summary, (1500, 1))


def report_fixture():
    start = datetime(2024, 2, 29, tzinfo=ZONE)
    edges = [start + i * DAY for i in range(4)]
    samples = {"a": [0] * 1440 + [ABSENT] * 1440 + [None] * 60 + [2] * 1380}
    items = []
    for i, (status, count) in enumerate(
        [("complete", 1440), ("no_records", 0), ("incomplete", 1380)]
    ):
        sources = []
        if count:
            sources.append(
                dict(
                    source_id="a",
                    sample_records=1440,
                    non_null_records=count,
                    coverage=dict(
                        expected_points=1440,
                        unique_observed_points=1440,
                        missing_points=0,
                        valid_points=count,
                        null_points=1440 - count,
                        complete=count == 1440,
                        cross_source_filling_performed=False,
                        duplicate_records=0,
                        conflicting_points=0,
                        off_grid_points=0,
                    ),
                )
            )
        items.append(
            dict(
                start_time=edges[i].isoformat(),
                end_time=edges[i + 1].isoformat(),
                metric_ref={},
                query_index=0,
                cache_hit=False,
                cache_written=True,
                index_written=True,
                observation_ref=str(i),
                assessment=dict(
                    scan_complete=True,
                    sample_status=status,
                    reported_sources=len(sources),
                    complete_sources=int(count == 1440),
                ),
                result=dict(
                    status="ok",
                    data=dict(scan_complete=True, missing_tables=[], sources=sources),
                ),
            )
        )
    return (
        dict(
            items=items,
            all_windows_queried=True,
            sources_merged=False,
            incomplete_windows=[],
        ),
        edges,
        samples,
    )


@pytest.mark.parametrize(
    "fault",
    ["shift", "missing", "status", "reused", "wrong_count", "wrong_mode", "incomplete"],
)
def test_daily_report_must_match_exact_calendar_and_sql(fault):
    report, edges, samples = report_fixture()
    assert len(check_report(report, {}, edges, samples, hit=False)) == 3
    items = report["items"]
    if fault == "shift":
        items[1]["start_time"] = items[0]["start_time"]
    elif fault == "missing":
        items.pop()
    elif fault == "status":
        items[1]["assessment"]["sample_status"] = "complete"
    elif fault == "reused":
        items[1]["observation_ref"] = items[0]["observation_ref"]
    elif fault == "wrong_count":
        items[2]["result"]["data"]["sources"][0]["coverage"]["valid_points"] += 1
    elif fault == "wrong_mode":
        items[1]["cache_hit"] = True
    else:
        report["incomplete_windows"].append({"query_index": 0})
    with pytest.raises((AssertionError, ValueError)):
        check_report(report, {}, edges, samples, hit=False)


@pytest.mark.parametrize("lookback", [False, True])
def test_real_sqlite_cross_month_stats_cache_and_index(tmp_path, monkeypatch, lookback):
    import asyncio
    from contextlib import closing
    import json
    import sqlite3

    from data_gateway.service import Gateway
    from grid_database.domain.coverage_index import source_revision
    from grid_database.domain.object_metrics import ObjectMetrics
    from pathlib import Path
    from scripts.capstone_plant_coverage import annual_timeline, indexed_windows

    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "services/epri-query-mcp/src")
    )
    from epri_query.database.backend import DatabaseBackend
    from epri_query.database.drivers import SQLiteDriver
    from epri_query.database.exploration import Exploration
    from scripts.capstone_plant_daily import read_minutes
    from scripts.capstone_plant_multiday import verify_multiday
    from scripts.capstone_year_boundary import MINUTE_FIELDS

    path = tmp_path / "data.sqlite"
    settings = dict(driver="sqlite", schemas=["main"], source_id="fixture")
    config = tmp_path / "gateway.json"
    config.write_text(
        json.dumps(
            dict(
                data_backend="database",
                database=dict(settings, data_path=path.name),
                metadata_database=dict(settings, metadata_path=path.name),
                database_series=[
                    dict(
                        id="power",
                        table_pattern="main.H_{year}",
                        value_columns=MINUTE_FIELDS,
                        sample_seconds=60,
                        bucket_seconds=3600,
                    )
                ],
                limits=dict(cache_path="cache.sqlite"),
            )
        )
    )
    with closing(sqlite3.connect(path)) as db:
        db.execute(
            f"CREATE TABLE H_2024(ID TEXT,MEAS_TYPE TEXT,DATASOURCE_ID TEXT,CREATE_TIME TIMESTAMP,{','.join(f + ' DECIMAL' for f in MINUTE_FIELDS)}, PRIMARY KEY(ID,MEAS_TYPE,DATASOURCE_ID,CREATE_TIME))"
        )
        db.execute("CREATE VIEW t_abc AS SELECT * FROM H_2024")
        for key in ("a", "b"):
            records = [
                ("2024-02-29 23:00:00", [0] * 60),
                ("2024-03-02 00:00:00", [12] * 60),
                ("2024-03-02 01:00:00", [None if key == "b" else 12] * 60),
            ]
            if lookback:
                records = [
                    ("2024-02-28 23:00:00", [9] * 15 + [0] * 45),
                    ("2024-02-29 00:00:00", [0 if key == "a" else 1] * 60),
                    ("2024-03-02 00:00:00", [0 if key == "a" else 2] * 60),
                    ("2024-03-02 01:00:00", [12 if key == "a" else 0] * 60),
                ]
            for stamp, values in records:
                db.execute(
                    f"INSERT INTO H_2024 VALUES ({','.join('?' * 64)})",
                    ("site", "P", key, stamp, *values),
                )
        db.commit()
        gateway = Gateway.from_file(config)
        ref = dict(
            mapping_id="power",
            measurement_id="P",
            measurement_object_type="plant",
            object_ref=dict(object_id="site", object_type="plant"),
            revision=source_revision(gateway),
        )
        monkeypatch.setattr(
            ObjectMetrics,
            "list",
            lambda *args, **kwargs: dict(
                metrics=[dict(query_options=[dict(metric_ref=ref)])]
            ),
        )
        monkeypatch.setattr(
            "grid_database.database.access._dictionary",
            lambda *args: ({"NAME": "fixture"}, {"DESCR": "power"}, "MW", True),
        )
        timeline = annual_timeline(
            db.execute("SELECT DATASOURCE_ID,CREATE_TIME FROM H_2024")
        )

        async def query(
            tool, *, return_packet=False, partial=None, unavailable=None, **args
        ):
            packet = getattr(gateway, tool)(**args)
            assert packet["status"] == (
                "unavailable" if unavailable else "partial" if partial else "ok"
            ), packet["gaps"]
            if unavailable:
                assert packet["gaps"][0]["reason"] == unavailable
            return packet if return_packet else packet["data"]

        explorer = Exploration(
            DatabaseBackend(
                SQLiteDriver(path), schemas=["main"], allowed_tables=["main.H_2024"]
            )
        )
        calls = []

        async def call(provider, tool, **args):
            assert provider == "epri-query"
            calls.append(tool)
            if tool == "prepare_data_query":
                return explorer.prepare(**args)
            assert tool == "execute_data_query"
            return explorer.query(**args)

        saved = {}
        (window,) = asyncio.run(
            verify_multiday(
                query, ref, db, "t_abc", timeline, saved, call, "main.H_2024"
            )
        )
        a, b = window["sources"]
        if lookback:
            assert calls == ["prepare_data_query", "execute_data_query"] * 9
            assert "minimum_lookback" not in b
            assert a["extrema"]["min_occurrences"] == 120
            result = a["minimum_lookback"]
            assert result["in_window_minutes"] == 60
            assert result["preceding_equal_minutes"] == 45
            assert result["observed_run_minutes"] == 105
            assert result["preceding_boundary"] == "different"
            assert result["prior_day"] == dict(
                valid_valid=60, equal_valid_minutes=60, missing_row_missing_row=1380
            )
            assert result["interruption"] == dict(
                missing_row_missing_row=2820, equal_valid_minutes=0
            )
            alignment = result["gap_alignment"]
            assert alignment["window_minutes"] == 2940
            assert alignment["common_ranges"] == [[0, 60], [2880, 2940]]
            assert alignment["common_minutes"] == 120
            assert alignment["sources"] == [
                dict(valid=120, missing=2820, invalid=0),
                dict(valid=120, missing=2820, invalid=0),
            ]
            assert alignment["fixed"] == dict(slices=13, empty_common=11, partial=12)
            assert alignment["gap_edges"] == dict(
                slices=14, empty_common=12, partial=12
            )
            comparison = result["pair_comparison"]
            before, after = comparison["before"], comparison["after"]
            assert before["minutes"] == before["aligned_common_minutes"] == 105
            assert before["comparisons"]["equal_zero"] == 45
            assert before["comparisons"]["anchor_zero_only"] == 60
            assert after["minutes"] == after["aligned_common_minutes"] == 60
            assert after["comparisons"]["anchor_zero_only"] == 60
            for period in ("preceding_hour", "following_hour"):
                assert comparison[period]["anchor_zero_only"] == 60
                assert result[period] == dict(valid_valid=60, equal_valid_minutes=0)
            return
        assert calls == ["prepare_data_query", "execute_data_query"] * 7
        durations = a["extrema"]["consecutive"]
        assert durations["min"]["longest_minutes"] == 60
        assert durations["max"]["longest_minutes"] == 120
        assert durations["max"]["neighbors_checked"] == 2
        assert not durations["max"]["touches_window_edge"]
        assert a["extrema"] == dict(
            consecutive=durations,
            min_occurrences=60,
            max_occurrences=120,
            raw_minutes_checked=4,
            first_timestamps_verified=True,
        )
        assert b["extrema"]["max_occurrences"] == 60
        assert b["extrema"]["consecutive"]["max"]["stretches"] == [
            dict(minutes=60, before="missing_row", after="null")
        ]
        empty = [None] * 60 + [ABSENT] * 120
        assert (
            asyncio.run(
                read_minutes(
                    query, ref, "b", datetime(2024, 3, 2, 1, tzinfo=ZONE), empty, "MW"
                )
            )
            == empty
        )
        assert a["split_day"] is None
        assert b["split_day"] == dict(
            segments=2,
            summed_above_days=2,
            distinct_above_days=1,
            daily_counts_verified=True,
        )
        for source in (a, b):
            upper = source["test_boundaries"]["maximum"]
            assert upper["daily_above_minutes"] == [0, None, 0]
            assert upper["equal_minutes"] == source["extrema"]["max_occurrences"]
        assert a["test_boundaries"]["lower_median"]["above_days"] == 0
        lower = b["test_boundaries"]["lower_median"]
        assert lower["daily_above_minutes"] == [0, None, 60]
        assert lower["above_days"] == 1 and lower["daily_decimal_counts_match"]
        assert [x["native_columns"]["valid_minutes"] for x in (a, b)] == [180, 120]
        assert a["daily_valid_minutes"] == [60, 0, 120] and a["equal_day_mean_differs"]
        assert (
            b["daily_valid_minutes"] == [60, 0, 60] and not b["equal_day_mean_differs"]
        )
        pages, _ = asyncio.run(indexed_windows(query, ref, saved))
        assert pages == 2 and len(saved) == 3
