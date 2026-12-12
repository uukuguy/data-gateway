"""Coverage requires per-source evidence even if another source is complete."""

import pytest

from scripts.capstone_alignment_evidence import compare_sources


def summary(key, valid):
    return dict(
        source_id=key,
        sample_records=5,
        non_null_records=valid,
        coverage=dict(
            expected_points=5,
            unique_observed_points=5,
            valid_points=valid,
            null_points=5 - valid,
            complete=valid == 5,
            cross_source_filling_performed=False,
            missing_points=0,
            duplicate_records=0,
            conflicting_points=0,
            off_grid_points=0,
        ),
    )


def test_zero_null_and_absent_are_distinct():
    data = dict(sources=[], missing_tables=[], scan_complete=True)
    assert compare_sources(data, {}) == []
    data["sources"] = [summary("a", 5), summary("b", 0)]
    assert compare_sources(data, {"a": [0] * 5, "b": [None] * 5}) == [0, 5]
    with pytest.raises(AssertionError):
        compare_sources(data, {"a": [None] * 5, "b": [0] * 5})


@pytest.mark.parametrize(
    "field",
    [
        "missing_points",
        "duplicate_records",
        "conflicting_points",
        "off_grid_points",
        "cross_source_filling_performed",
        "null_points",
        "complete",
    ],
)
def test_false_coverage_claims_fail(field):
    row = summary("a", 0)
    row["coverage"][field] = True
    with pytest.raises(AssertionError):
        compare_sources(
            dict(sources=[row], missing_tables=[], scan_complete=True),
            {"a": [None] * 5},
        )


@pytest.mark.parametrize(
    "sources,missing,complete",
    [
        ([], ["missing"], True),
        ([], [], False),
        ([summary("a", 5)], [], True),
        ([summary("a", 5)] * 2, [], True),
    ],
)
def test_unverified_empty_result(sources, missing, complete):
    with pytest.raises(ValueError):
        compare_sources(
            dict(sources=sources, missing_tables=missing, scan_complete=complete), {}
        )


def test_alignment_receipt_checks_missing_and_null_positions_and_joint_bins():
    from scripts.capstone_alignment_evidence import check_bins

    query = dict(metric_ref={"id": "sample"}, source_id="test")
    null = dict(
        expected_points=1,
        duplicate_records=0,
        off_grid_points=0,
        conflicting_points=0,
        complete=False,
        valid_points=0,
        invalid_points=1,
        missing_points=0,
        mean=None,
        min=None,
        max=None,
    )
    item = dict(
        **query,
        source_status="unavailable",
        gaps=[{"reason": "no_valid_samples"}],
        sample_seconds=60,
        bins=[null.copy() for _ in range(5)],
    )
    data = dict(
        bin_seconds=60,
        cross_source_filling_performed=False,
        interpolation_performed=False,
        series=[item],
        common_coverage={"total_bins": 5, "complete_bin_indices": []},
    )
    args = (data, [query], [[None] * 5], ["no_valid_samples"])
    assert check_bins(*args) == 0
    data["common_coverage"]["complete_bin_indices"] = [0]
    with pytest.raises(AssertionError):
        check_bins(*args)
    data["common_coverage"]["complete_bin_indices"] = []
    item["bins"][0].update(invalid_points=0, missing_points=1)
    with pytest.raises(AssertionError):
        check_bins(*args)


@pytest.mark.parametrize(
    "defect",
    [
        "stale",
        "duplicate",
        "foreign",
        "live",
        "changed_result",
        "replaced",
        "unidentified",
        "skipped",
        "wrong_assessment",
    ],
)
def test_index_receipt_cannot_mix_observations(defect):
    import asyncio
    from scripts.capstone_plant_coverage import indexed_windows

    ref = {"revision": "source"}
    expected = {
        (i, i + 1): {
            "data": {
                "count": i,
                "scan_complete": True,
                "missing_tables": [],
                "sources": [],
            }
        }
        for i in range(3)
    }

    expected = {
        key: dict(observation_ref=str(key[0]), result=value)
        for key, value in expected.items()
    }

    async def gateway(tool, **args):
        assert tool == "list_metric_coverage_index"
        offset = args["offset"]
        if offset:
            assert args["expected_index_ref"] == "first"
        page = dict(
            index_ref="first",
            total_entries=3,
            source_revision="source",
            live_data_revalidated=False,
            whole_database_indexed=False,
            next_offset=2 if offset == 0 else None,
            entries=[],
        )
        for i in range(offset, min(3, offset + 2)):
            page["entries"].append(
                dict(
                    metric_ref=ref,
                    start_time=i,
                    end_time=i + 1,
                    observed_at_epoch=1,
                    assessment=dict(
                        scan_complete=True,
                        sample_status="no_records",
                        reported_sources=0,
                        complete_sources=0,
                    ),
                    **expected[i, i + 1],
                )
            )
        if offset:
            entry = page["entries"][0]
            if defect == "stale":
                page["index_ref"] = "second"
            if defect == "duplicate":
                entry.update(start_time=0, end_time=1)
            if defect == "foreign":
                entry["metric_ref"] = {"revision": "other"}
            if defect == "live":
                page["live_data_revalidated"] = True
            if defect == "replaced":
                entry["observation_ref"] = "fresh"
            if defect == "unidentified":
                entry["observation_ref"] = None
            if defect == "changed_result":
                entry["result"] = {}
            if defect == "wrong_assessment":
                entry["assessment"]["sample_status"] = "complete"
            if defect == "skipped":
                page["entries"] = []
        return page

    with pytest.raises(AssertionError):
        asyncio.run(indexed_windows(gateway, ref, expected))


def test_annual_bounds_use_all_actual_times_and_keep_sources_separate():
    from scripts.capstone_plant_coverage import annual_timeline, compare_annual

    stamps = ["2025-01-01 00:00:00", "2025-01-01 02:00:00", "2025-01-01 05:00:00"]
    rows = [(key, stamp) for key in ("A", "B") for stamp in reversed(stamps)]
    timeline = annual_timeline(rows)
    year = dict(
        year=2025,
        status="records_found",
        sources=[
            dict(
                source_id=key,
                record_count=3,
                first_record_time=stamps[0],
                last_record_time=stamps[2],
                record_span_slots=6,
                minimum_missing_record_slots=3,
                calendar_year_bounds=dict(
                    record_slots=8760,
                    leading_missing_slots=0,
                    trailing_missing_slots=8754,
                    minimum_missing_slots=8757,
                ),
            )
            for key in ("B", "A")
        ],
    )
    assert (
        compare_annual(year, timeline)
        == [dict(records=3, missing_hour_slots=3, gap_windows=2)] * 2
    )
    with pytest.raises(AssertionError):
        annual_timeline(rows + rows[:1])
    bounds = year["sources"][0]["calendar_year_bounds"]
    for field in bounds:
        bounds[field] += 1
        with pytest.raises(AssertionError):
            compare_annual(year, timeline)
        bounds[field] -= 1
    year["sources"][0]["minimum_missing_record_slots"] = 0
    with pytest.raises(AssertionError):
        compare_annual(year, timeline)
    with pytest.raises(AssertionError):
        compare_annual(
            dict(status="records_found", sources=year["sources"][1:]), timeline
        )


def test_annual_minute_counts_preserve_zero_null_and_missing_hour():
    from scripts.capstone_plant_coverage import minute_profiles, minute_summary

    records = [
        ("a", "2025-01-01 00:00:00", *([None] * 60)),
        ("b", "2025-01-01 00:00:00", *([0] * 60)),
        ("a", "2025-01-01 02:00:00", 0, *([None] * 59)),
    ]
    timeline, profiles = minute_profiles(records, 2025)
    assert len(timeline["a"][1]) == 1
    assert minute_summary(profiles["a"]) == dict(
        non_null_minutes=1,
        null_minutes=119,
        all_null_hours=1,
        partial_hours=1,
        fully_populated_hours=0,
    )
    assert minute_summary(profiles["b"]) == dict(
        non_null_minutes=60,
        null_minutes=0,
        all_null_hours=0,
        partial_hours=0,
        fully_populated_hours=1,
    )
    for bad in (
        records[0][:-1],
        ("", *records[0][1:]),
        ("a", "2024-01-01 01:00:00", *records[0][2:]),
    ):
        with pytest.raises(ValueError):
            minute_profiles(records + [bad], 2025)


@pytest.mark.parametrize(
    "defect", ["missing", "duplicate", "swapped", "position", "record_count"]
)
def test_annual_receipt_requires_per_source_per_minute_identity(defect):
    from scripts.capstone_plant_coverage import minute_profiles, compare_minute_batch

    records = [
        (key, "2025-01-01 00:00:00", *values, *([None] * 58))
        for key, values in [("a", [1, None]), ("b", [None, 1])]
    ]
    _, profiles = minute_profiles(records, 2025)
    rows = [
        {"t.DATASOURCE_ID": "a", "records": 1, "V00": 1, "V01": 0},
        {"t.DATASOURCE_ID": "b", "records": 1, "V00": 0, "V01": 1},
    ]
    fields = ("V00", "V01")
    compare_minute_batch(rows[::-1], profiles, fields)
    if defect == "missing":
        rows.pop()
    elif defect == "duplicate":
        rows.append(rows[0])
    elif defect == "swapped":
        rows[0]["t.DATASOURCE_ID"], rows[1]["t.DATASOURCE_ID"] = "b", "a"
    elif defect == "position":
        rows[0].update(V00=0, V01=1)
    else:
        rows[0]["records"] = 2
    with pytest.raises(ValueError):
        compare_minute_batch(rows, profiles, fields)


def test_native_minute_batches_cover_all_positions_once_and_require_index(monkeypatch):
    import asyncio
    from scripts import capstone_plant_coverage as module

    records = [
        (
            key,
            "2025-01-01 00:00:00",
            *[None if i % 2 == parity else 0 for i in range(60)],
        )
        for key, parity in (("a", 0), ("b", 1))
    ]
    _, profiles = module.minute_profiles(records, 2025)
    checked = []

    async def execute(call, request, *, require_index):
        assert require_index
        assert request["table"] == module.TABLE + "2025"
        assert request["filters"] == [
            dict(field="t.ID", op="eq", value="site"),
            dict(field="t.MEAS_TYPE", op="eq", value=module.MEASURE),
        ]
        assert request["group_by"] == ["t.DATASOURCE_ID"]
        assert request["limit"] > len(records)
        count, *fields = request["aggregates"]
        assert count == {"op": "count", "field": "*", "as": "records"}
        assert len(fields) + 2 <= 40
        result = [{"t.DATASOURCE_ID": key, "records": 1} for key, *_ in records]
        for field in fields:
            name = field["as"]
            assert field["op"] == "count" and field["field"] == "t." + name
            checked.append(name)
            for row, record in zip(result, records, strict=True):
                row[name] = int(record[2 + int(name[1:])] is not None)
        return result

    monkeypatch.setattr(module, "execute", execute)
    asyncio.run(module.verify_minutes(None, module.TABLE + "2025", "site", profiles))
    assert checked == [f"V{i:02d}" for i in range(60)]


def test_hourly_receipt_uses_real_gateway_counts_and_null_positions(
    tmp_path, monkeypatch
):
    import asyncio
    import json
    import sqlite3
    from contextlib import closing
    from data_gateway.service import Gateway
    from grid_database.domain.coverage_index import source_revision
    from grid_database.domain.object_metrics import ObjectMetrics
    from grid_database.database import access
    from scripts.capstone_plant_coverage import (
        MINUTE_FIELDS,
        MEASURE,
        minute_profiles,
        verify_exception_hours,
        verify_cached_window,
        year_boundary,
    )

    path = tmp_path / "sample.db"
    config = tmp_path / "gateway.json"
    config.write_text(
        json.dumps(
            dict(
                data_backend="database",
                database=dict(
                    driver="sqlite",
                    data_path=path.name,
                    schemas=["main"],
                    source_id="test",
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
                limits=dict(cache_path="cache.sqlite"),
            )
        )
    )
    gateway = Gateway.from_file(config)
    mapping = gateway.catalog.settings.database_series[0]
    monkeypatch.setattr(ObjectMetrics, "_validate_ref", lambda self, ref: mapping)
    monkeypatch.setattr(access, "_dictionary", lambda *args: ({}, {}, "MW", True))
    ref = dict(
        mapping_id="power",
        object_ref=dict(object_id="site", object_type="plant"),
        measurement_id=MEASURE,
    )

    async def call(
        tool, *, partial=None, unavailable=None, return_packet=False, **args
    ):
        packet = getattr(gateway, tool)(**args)
        assert packet["status"] == ("unavailable" if unavailable else "partial")
        assert packet["gaps"][0]["reason"] == (unavailable or partial)
        return packet if return_packet else packet["data"]

    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute(
            f"CREATE TABLE H_2025(ID TEXT, MEAS_TYPE TEXT,DATASOURCE_ID TEXT,CREATE_TIME TIMESTAMP,{','.join(MINUTE_FIELDS)},PRIMARY KEY(ID,MEAS_TYPE,DATASOURCE_ID,CREATE_TIME))"
        )
        rows = [
            ("a", "2025-01-01 00:00:00", *([None] * 60)),
            ("b", "2025-01-01 00:00:00", *([1] * 60)),
            ("a", "2025-01-01 01:00:00", 0, None, *([2] * 58)),
            ("b", "2025-01-01 01:00:00", None, 0, *([3] * 58)),
        ]
        db.executemany(
            "INSERT INTO H_2025 VALUES(" + ",".join("?" * 64) + ")",
            [("site", MEASURE, *row) for row in rows],
        )
        ref["revision"] = source_revision(gateway)
        _, profiles = minute_profiles(rows, 2025)
        result = asyncio.run(
            verify_exception_hours(call, ref, db, "H_2025", "site", profiles)
        )
        assert result == dict(
            distinct_hours=2,
            source_hours_checked=3,
            common_minutes=58,
            cached_null_minute_verified=True,
            incomplete_hour_buckets_checked=3,
        )

        from datetime import datetime

        asyncio.run(
            verify_cached_window(
                call,
                ref,
                "b",
                datetime.fromisoformat("2025-01-01T01:00:00+08:00"),
                rows[-1][2:],
                missing_hour=True,
            )
        )

        monkeypatch.setattr("scripts.capstone_plant_coverage.TABLE", "main.H_")
        expected = asyncio.run(year_boundary(call, ref, db, "H_2025", "site"))
        page = gateway.list_metric_coverage_index(metric_ref=ref)["data"]
        assert page["live_data_revalidated"] is False
        assert [x["assessment"]["sample_status"] for x in page["entries"]] == [
            "no_records",
            "unverified",
        ]
        assert [
            dict(observation_ref=x["observation_ref"], result=x["result"])
            for x in page["entries"]
        ] == list(expected.values())
