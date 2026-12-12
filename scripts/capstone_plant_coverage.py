"""Read-only plant-level evidence for the local business copy. No generator inference."""

from datetime import datetime, timedelta, timezone
from math import fsum, isclose
from decimal import Decimal
import re

from scripts.capstone_bucket_evidence import ABSENT, MINUTE, STATISTICS, check_buckets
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


def check_bins(data, queries, samples, reasons, *, size=5, start=None):
    assert data["bin_seconds"] == 60 and not data["cross_source_filling_performed"]
    assert not data["interpolation_performed"]
    common = set(range(size))
    for item, query, values, reason in zip(
        data["series"], queries, samples, reasons, strict=True
    ):
        assert (
            item["metric_ref"] == query["metric_ref"]
            and item["source_id"] == query["source_id"]
        )
        assert item["sample_seconds"] == 60 and len(item["bins"]) == size
        if reason:
            assert (
                item["source_status"]
                == ("partial" if reason == "insufficient_coverage" else "unavailable")
                and item["gaps"][0]["reason"] == reason
            )
        else:
            assert item["source_status"] == "ok" and not item["gaps"]
        for index, row in enumerate(item["bins"]):
            if start is not None:
                assert datetime.fromisoformat(row["start_time"]) == start + timedelta(
                    minutes=index
                )
                assert datetime.fromisoformat(row["end_time"]) == start + timedelta(
                    minutes=index + 1
                )
            missing = values is None
            invalid = not missing and values[index] is None
            valid = not missing and not invalid
            assert row["expected_points"] == 1 and row["complete"] is valid
            assert (
                row["missing_points"],
                row["invalid_points"],
                row["valid_points"],
            ) == (int(missing), int(invalid), int(valid))
            if not valid:
                common.discard(index)
            expected = float(values[index]) if valid else None
            assert row["mean"] == row["min"] == row["max"] == expected
    coverage = data["common_coverage"]
    assert coverage["total_bins"] == size and coverage[
        "complete_bin_indices"
    ] == sorted(common)
    return len(common)


async def align(gateway, bounds, refs, samples, reasons):
    queries = [dict(metric_ref=ref, source_id=key) for ref, key in refs]
    data = await gateway(
        "align_object_metrics",
        queries=queries,
        bin_seconds=60,
        partial="alignment_incomplete" if any(reasons) else None,
        **bounds,
    )
    start = datetime.fromisoformat(bounds["start_time"])
    size = (datetime.fromisoformat(bounds["end_time"]) - start) // timedelta(minutes=1)
    return check_bins(data, queries, samples, reasons, size=size, start=start)


def check_assessment(item, expected):
    # The caller verifies the source observations against the business copy.
    sources = expected["sources"]
    scanned = not expected["missing_tables"]
    assert expected["scan_complete"] is scanned
    complete = sum(s["coverage"]["complete"] for s in sources)
    if not scanned:
        status = "unverified"
    elif not sources:
        status = "no_records"
    else:
        status = "complete" if complete == len(sources) else "incomplete"
    assert item["assessment"] == dict(
        scan_complete=scanned,
        sample_status=status,
        reported_sources=len(sources),
        complete_sources=complete,
    )


async def year_boundary(gateway, ref, db, table, site):
    boundary = datetime.fromisoformat("2026-01-01T00:00:00+08:00")
    assert (
        db.execute(
            f"SELECT 1 FROM {table} WHERE ID=? AND MEAS_TYPE=? AND CREATE_TIME>=? LIMIT 1",
            (site, MEASURE, "2025-12-31 23:00:00"),
        ).fetchone()
        is None
    )
    edges = [boundary - 5 * MINUTE, boundary, boundary + 5 * MINUTE]
    expected = {}
    for mode in ("refresh", "use"):
        report = await gateway(
            "get_metric_coverage_report",
            queries=[dict(metric_ref=ref)],
            start_time=edges[0].isoformat(),
            end_time=edges[-1].isoformat(),
            cache_mode=mode,
            partial="coverage_items_incomplete",
        )
        assert report["all_windows_queried"] is False
        assert report["incomplete_windows"] == [
            dict(
                query_index=0,
                reason="missing_annual_partition",
                action="check_partition",
                start_time=boundary.isoformat(),
                end_time=edges[-1].isoformat(),
            )
        ]
        for i, (item, left, right) in enumerate(
            zip(report["items"], edges[:-1], edges[1:], strict=True)
        ):
            key = (left.isoformat(), right.isoformat())
            assert (item["start_time"], item["end_time"]) == key
            assert item["metric_ref"] == ref and item["query_index"] == 0
            assert item["cache_hit"] is (mode == "use")
            assert item["index_written"] is (mode == "refresh")
            result = item["result"]
            assert result["status"] == ("partial" if i else "ok")
            assert result["data"]["sources"] == []
            assert result["data"]["missing_tables"] == ([TABLE + "2026"] if i else [])
            if i:
                assert result["gaps"][0]["reason"] == "missing_annual_partition"
            check_assessment(item, result["data"])
            if mode == "refresh":
                expected[key] = result
            else:
                assert result == expected[key]
    return expected


async def daily(gateway, bounds, ref, expected):
    incomplete = bool(expected["missing_tables"])
    for mode in ("refresh", "use"):
        report = await gateway(
            "get_metric_coverage_report",
            queries=[dict(metric_ref=ref)],
            cache_mode=mode,
            partial="coverage_items_incomplete" if incomplete else None,
            **bounds,
        )
        assert (
            report["all_windows_queried"] is not incomplete
            and not report["sources_merged"]
        )
        (item,) = report["items"]
        assert item["metric_ref"] == ref and item["cache_hit"] is (mode == "use")
        result = item["result"]
        assert result["status"] == ("partial" if incomplete else "ok")
        assert result["data"] == expected
        check_assessment(item, expected)
        if incomplete:
            assert result["gaps"][0]["reason"] == "missing_annual_partition"
        if mode == "refresh":
            original = result
        else:
            assert result == original and not item["index_written"]

    return {(item["start_time"], item["end_time"]): original}


async def indexed_windows(gateway, ref, expected):
    tool = "list_metric_coverage_index"
    entries = {}
    token = None
    total = None
    pages = 0
    while True:
        args = dict(metric_ref=ref, limit=2, offset=len(entries))
        if token:
            args["expected_index_ref"] = token
        page = await gateway(tool, **args)
        if token is None:
            token = page["index_ref"]
            total = page["total_entries"]
            assert token and total >= len(expected)
        assert page["index_ref"] == token and page["total_entries"] == total
        assert page["source_revision"] == ref["revision"]
        assert (
            page["live_data_revalidated"] is False
            and page["whole_database_indexed"] is False
        )
        assert len(page["entries"]) == min(2, total - len(entries))
        for item in page["entries"]:
            key = (item["start_time"], item["end_time"])
            assert item["metric_ref"] == ref and key not in entries
            assert item["observed_at_epoch"] > 0
            entries[key] = item
        pages += 1
        assert page["next_offset"] == (len(entries) if len(entries) < total else None)
        if page["next_offset"] is None:
            break
    for key, result in expected.items():
        assert entries[key]["result"] == result
        check_assessment(entries[key], result["data"])
    return pages, token


async def verify_mixed_report(gateway, metric, bounds, good, empty, target, originals):
    """Replay one failed window only, keeping both successful observations pinned."""
    report_tool = "get_metric_coverage_report"
    index_tool = "list_metric_coverage_index"
    stale = dict(target, revision="expired-fixture")
    refs = [good, stale, empty]
    baseline = await gateway(index_tool, limit=1)
    pins = []
    for ref in (good, empty):
        page = await gateway(index_tool, metric_ref=ref, limit=1)
        pins.append(page["index_ref"])

    for _ in range(2):
        report = await gateway(
            report_tool,
            queries=[dict(metric_ref=r) for r in refs],
            cache_mode="use",
            partial="coverage_items_incomplete",
            **bounds,
        )
        assert report["all_windows_queried"] is False
        (failure,) = report["incomplete_windows"]
        assert failure == dict(
            query_index=1,
            reason="metric_revision_changed",
            action="rediscover_metric",
            **bounds,
        )
        for i, (item, ref) in enumerate(zip(report["items"], refs, strict=True)):
            assert item["query_index"] == i and item["metric_ref"] == ref
            assert all(item[k] == v for k, v in bounds.items())
            assert not item["index_written"]
            child = item["result"]
            if i == failure["query_index"]:
                assert not item["cache_hit"] and child["status"] == "error"
                assert child["gaps"][0]["reason"] == failure["reason"]
                assert item["assessment"]["sample_status"] == "unverified"
            else:
                assert item["cache_hit"] and child == originals[i]
                check_assessment(item, child["data"])
    await gateway(index_tool, limit=1, expected_index_ref=baseline["index_ref"])

    original = refs[failure["query_index"]]
    fresh = await metric(original["object_ref"]["object_id"])
    assert fresh == target
    retry = {k: failure[k] for k in ("start_time", "end_time")}
    report = await gateway(
        report_tool, queries=[dict(metric_ref=fresh)], cache_mode="refresh", **retry
    )
    assert report["all_windows_queried"] and report["incomplete_windows"] == []
    (fixed,) = report["items"]
    assert fixed["metric_ref"] == fresh and fixed["query_index"] == 0
    assert fixed["index_written"] and not fixed["cache_hit"]
    assert all(fixed[k] == v for k, v in retry.items())
    assert compare_sources(fixed["result"]["data"], {}) == []
    check_assessment(fixed, fixed["result"]["data"])
    for ref, pin in zip((good, empty), pins, strict=True):
        page = await gateway(
            index_tool, metric_ref=ref, limit=1, expected_index_ref=pin
        )
        assert page["index_ref"] == pin
    await indexed_windows(
        gateway, fresh, {(retry["start_time"], retry["end_time"]): fixed["result"]}
    )
    return dict(
        mixed_queries=3,
        failed_query_index=1,
        failed_attempts_uncached=2,
        recovered_windows=1,
        recovery_status=fixed["assessment"]["sample_status"],
        successful_indexes_unchanged=True,
    )


async def check_index(gateway, ref, empty_ref, expected, empty_expected):
    tool = "list_metric_coverage_index"
    pages, token = await indexed_windows(gateway, ref, expected)
    assert pages >= 2
    _, empty_token = await indexed_windows(gateway, empty_ref, empty_expected)
    assert token != empty_token
    await gateway(
        tool,
        metric_ref=empty_ref,
        offset=2,
        expected_index_ref=token,
        reject="coverage_index_changed",
    )
    await gateway(
        tool,
        metric_ref=dict(ref, revision="expired-fixture"),
        reject="metric_revision_changed",
    )
    # Refresh a single existing observation, preserving the number of records.
    bounds = window(datetime.fromisoformat(WINDOWS[0]))
    key = (bounds["start_time"], bounds["end_time"])
    report = await gateway(
        "get_metric_coverage_report",
        queries=[dict(metric_ref=ref)],
        cache_mode="refresh",
        **bounds,
    )
    (item,) = report["items"]
    assert item["index_written"] and not item["cache_hit"]
    assert item["result"]["data"] == expected[key]["data"]
    assert (
        item["result"]["provenance"]["request_id"]
        != expected[key]["provenance"]["request_id"]
    )
    await gateway(
        tool,
        metric_ref=ref,
        offset=2,
        expected_index_ref=token,
        reject="coverage_index_changed",
    )
    unaffected = await gateway(
        tool, metric_ref=empty_ref, expected_index_ref=empty_token
    )
    assert unaffected["index_ref"] == empty_token
    again, current = await indexed_windows(
        gateway, ref, {**expected, key: item["result"]}
    )
    assert again == pages and current != token
    return dict(
        filtered_pages=pages,
        windows_verified=len(expected) + len(empty_expected),
        refresh_rejected_old_page=True,
        unrelated_metric_unchanged=True,
        stale_metric_rejected=True,
        historical_only=True,
    )


MINUTE_FIELDS = tuple(f"V{i:02d}" for i in range(60))


def minute_profiles(rows, year, *, expected_sources=2):
    """Count stored values separately from absent hours, without filling between sources."""
    profiles = {}
    hours = []
    for source, stamp, *values in rows:
        if (
            not source
            or len(values) != 60
            or datetime.fromisoformat(stamp).year != year
        ):
            raise ValueError("unexpected annual record identity or minute layout")
        hours.append((source, stamp))
        profile = profiles.setdefault(
            source, dict(counts=[0] * 60, full=0, partial=0, empty=0)
        )
        present = 0
        for index, value in enumerate(values):
            if value is not None:
                profile["counts"][index] += 1
                present += 1
        profile["full" if present == 60 else "partial" if present else "empty"] += 1
    return annual_timeline(hours, expected_sources=expected_sources), profiles


def compare_minute_batch(rows, profiles, fields):
    expected = {}
    for key, profile in profiles.items():
        expected[key] = {
            "t.DATASOURCE_ID": key,
            "records": profile["full"] + profile["partial"] + profile["empty"],
            **{field: profile["counts"][int(field[1:])] for field in fields},
        }
    actual = {row["t.DATASOURCE_ID"]: row for row in rows}
    if len(actual) != len(rows) or actual != expected:
        raise ValueError("native and local annual minute counts differ")


async def verify_minutes(call, table, site, profiles, *, measurement_id=MEASURE):
    # The native contract caps a request at 40 outputs. Keep a row count in
    # each batch so absence cannot be confused with an all-null projection.
    for start in (0, 30):
        fields = MINUTE_FIELDS[start : start + 30]
        request = dict(
            table=table,
            group_by=["t.DATASOURCE_ID"],
            filters=[
                dict(field="t.ID", op="eq", value=site),
                dict(field="t.MEAS_TYPE", op="eq", value=measurement_id),
            ],
            aggregates=[{"op": "count", "field": "*", "as": "records"}]
            + [{"op": "count", "field": "t." + field, "as": field} for field in fields],
            limit=3,
        )
        rows = await execute(call, request, require_index=True)
        compare_minute_batch(rows, profiles, fields)


def minute_summary(profile):
    non_null = sum(profile["counts"])
    slots = 60 * (profile["full"] + profile["partial"] + profile["empty"])
    return dict(
        non_null_minutes=non_null,
        null_minutes=slots - non_null,
        all_null_hours=profile["empty"],
        partial_hours=profile["partial"],
        fully_populated_hours=profile["full"],
    )


def annual_timeline(rows, *, expected_sources=2):
    # Check actual timestamp positions, independently of the gateway's count lower bound.
    by_source = {}
    for key, timestamp in rows:
        stamp = datetime.fromisoformat(timestamp)
        assert stamp.tzinfo is None and not (
            stamp.minute or stamp.second or stamp.microsecond
        )
        by_source.setdefault(key, []).append(stamp)
    assert len(by_source) == expected_sources
    result = {}
    for key, stamps in by_source.items():
        assert len(set(stamps)) == len(stamps)
        stamps.sort()
        hour = timedelta(hours=1)
        gaps = [(a + hour, b) for a, b in zip(stamps, stamps[1:]) if b - a > hour]
        result[key] = (stamps, gaps)
    return result


def compare_annual(year, timeline):
    sources = {s["source_id"]: s for s in year["sources"]}
    assert year["status"] == "records_found" and len(sources) == len(year["sources"])
    assert sources.keys() == timeline.keys()
    summaries = []
    for key, (stamps, gaps) in timeline.items():
        source = sources[key]
        assert source["record_count"] == len(stamps)
        assert datetime.fromisoformat(source["first_record_time"]) == stamps[0]
        assert datetime.fromisoformat(source["last_record_time"]) == stamps[-1]
        missing = sum((b - a) // timedelta(hours=1) for a, b in gaps)
        assert source["record_span_slots"] == len(stamps) + missing
        assert source["minimum_missing_record_slots"] == missing
        hour = timedelta(hours=1)
        start = datetime(year["year"], 1, 1)
        stop = datetime(year["year"] + 1, 1, 1)
        assert source["calendar_year_bounds"] == dict(
            record_slots=(stop - start) // hour,
            leading_missing_slots=(stamps[0] - start) // hour,
            trailing_missing_slots=(stop - stamps[-1]) // hour - 1,
            minimum_missing_slots=(stop - start) // hour - len(stamps),
        )
        summaries.append(
            dict(records=len(stamps), missing_hour_slots=missing, gap_windows=len(gaps))
        )
    return summaries


def check_hour(packet, start, key, values, *, statistics):
    if statistics:
        assert len(packet["data"]) == 1
        packet = packet["data"][0]["result"]
    quality = packet["calculation"]
    valid = [float(value) for value in values if value is not None]
    assert len(values) == quality["expected_points"] == quality["received_points"] == 60
    assert (
        quality["unobserved_points"]
        == quality["off_grid_points"]
        == quality["duplicate_records"]
        == 0
    )
    assert quality["valid_points"] == len(valid)
    assert quality["invalid_points"] == quality["missing_points"] == 60 - len(valid)
    assert packet["provenance"]["source_id"] == key
    if not valid:
        assert packet["status"] == "unavailable" and not packet["data"]
        assert packet["gaps"][0]["reason"] == "no_valid_samples"
        return
    assert packet["status"] == "partial" and quality["coverage"] == "partial"
    assert packet["gaps"][0]["reason"] == "insufficient_coverage"
    data = packet["data"]
    if statistics:
        assert data["count"] == len(valid)
        assert isclose(
            data["mean"], fsum(valid) / len(valid), rel_tol=1e-12, abs_tol=1e-12
        )
        for label, func in (("min", min), ("max", max)):
            target = func(valid)
            pos = next(
                i for i, v in enumerate(values) if v is not None and float(v) == target
            )
            assert data[label]["value"] == target
            assert datetime.fromisoformat(data[label]["time"]) == start + timedelta(
                minutes=pos
            )
    else:
        check_raw_points(data, start, key, values, "MW")


def check_raw_points(data, start, key, values, unit):
    assert data["unit"] == unit
    observed = ((i, v) for i, v in enumerate(values) if v is not ABSENT)
    for point, (i, value) in zip(data["points"], observed, strict=True):
        assert point["source_id"] == key
        assert datetime.fromisoformat(point["time"]) == start + timedelta(minutes=i)
        assert point["valid"] is (value is not None)
        if value is None:
            assert point["source_value"] is point["value"] is None
        else:
            assert Decimal(point["source_value"]) == Decimal(str(value))
            assert point["value"] == float(value)


async def verify_hour_buckets(gateway, ref, key, start, samples, *, hit):
    end = start + len(samples) * MINUTE
    edges = [start.replace(minute=0)]
    while edges[-1] < end:
        edges.append(edges[-1] + timedelta(hours=1))
    packet = await gateway(
        "query_object_series",
        metric_ref=ref,
        source_id=key,
        start_time=start.isoformat(),
        end_time=end.isoformat(),
        statistics=STATISTICS,
        resolution="hour",
        cache_mode="use" if hit else "bypass",
        partial="query_partial",
        return_packet=True,
    )
    check_buckets(packet, key, start, samples, "hour", edges, hit=hit)


async def verify_cached_window(gateway, ref, key, start, values, *, missing_hour=False):
    """Use a known hour and optionally the following absent record as an oracle."""
    minute = timedelta(minutes=1)
    assert len(values) == 60 and any(v is not None for v in values)
    end = 120 if missing_hour else 60
    windows = [(0, end)]
    if missing_hour:
        windows.extend([(55, 65), (60, 120)])
    else:
        pos = values.index(None)
        windows.append((pos, pos + 1))

    def check_counts(item, left, right):
        observed = values[left:right]
        valid = [float(v) for v in observed if v is not None]
        assert item["expected_points"] == right - left
        assert item["received_points"] == len(observed)
        assert item["valid_points"] == len(valid)
        assert item["invalid_points"] == len(observed) - len(valid)
        assert item["unobserved_points"] == right - left - len(observed)
        assert item["off_grid_points"] == 0
        return valid

    origins = []
    for index, (left, right) in enumerate(windows):
        observed = values[left:right]
        reason = None
        if not any(v is not None for v in observed):
            reason = "no_valid_samples" if observed else "no_records"
        packet = await gateway(
            "query_object_series",
            metric_ref=ref,
            source_id=key,
            start_time=(start + left * minute).isoformat(),
            end_time=(start + right * minute).isoformat(),
            statistics=["count", "mean"],
            cache_mode="use",
            partial=None if reason else "query_partial",
            unavailable=reason,
            return_packet=True,
        )
        (entry,) = packet["data"]
        result = entry["result"]
        assert result["provenance"]["source_id"] == key
        quality = result["calculation"]
        valid = check_counts(quality, left, right)
        if valid:
            assert result["data"]["count"] == len(valid)
            assert isclose(
                result["data"]["mean"],
                fsum(valid) / len(valid),
                rel_tol=1e-12,
                abs_tol=1e-12,
            )
        cache = quality["cache"]
        assert (
            cache["intervals_complete"]
            and len(cache["intervals"]) == cache["interval_count"]
        )
        cursor = left
        for part in cache["intervals"]:
            assert datetime.fromisoformat(part["start"]) == start + cursor * minute
            stop, remainder = divmod(
                datetime.fromisoformat(part["end"]) - start, minute
            )
            assert not remainder and cursor < stop <= right and part["stored"]
            check_counts(part, cursor, stop)
            if index:
                assert part["reused"] and any(
                    a <= cursor < stop <= b
                    and request == part["source_query_id"]
                    and acquired == part["acquired_at"]
                    for a, b, request, acquired in origins
                )
            else:
                origins.append(
                    (cursor, stop, part["source_query_id"], part["acquired_at"])
                )
            cursor = stop
        assert cursor == right
        if index:
            assert quality["cache_hit"] and cache["fetched_intervals"] == 0

    if missing_hour:
        samples = list(values) + [ABSENT] * 60
        await verify_hour_buckets(gateway, ref, key, start, samples, hit=True)
        await verify_hour_buckets(
            gateway, ref, key, start + 55 * MINUTE, samples[55:65], hit=True
        )


async def verify_exception_hours(gateway, ref, db, table, site, profiles):
    # Select every affected timestamp; then read both sources, including the
    # unaffected peer, for the independent minute-by-minute intersection.
    columns = ",".join(MINUTE_FIELDS)
    nulls = " OR ".join(f"{field} IS NULL" for field in MINUTE_FIELDS)
    stamps = db.execute(
        f"SELECT DISTINCT CREATE_TIME FROM {table} WHERE ID=? AND MEAS_TYPE=? AND ({nulls}) ORDER BY CREATE_TIME",
        (site, MEASURE),
    ).fetchall()
    checked = {key: 0 for key in profiles}
    common = 0
    checked_null = False
    for (stamp,) in stamps:
        rows = db.execute(
            f"SELECT DATASOURCE_ID,{columns} FROM {table} WHERE ID=? AND MEAS_TYPE=? AND CREATE_TIME=?",
            (site, MEASURE, stamp),
        ).fetchall()
        readings = {key: values for key, *values in rows}
        assert len(readings) == len(rows) and readings.keys() == profiles.keys()
        start = datetime.fromisoformat(stamp).replace(
            tzinfo=timezone(timedelta(hours=8))
        )
        bounds = dict(
            start_time=start.isoformat(),
            end_time=(start + timedelta(hours=1)).isoformat(),
        )
        reasons = []
        for key, values in readings.items():
            if None not in values:
                reasons.append(None)
                continue
            checked[key] += 1
            empty = all(v is None for v in values)
            if empty:
                # A fully unavailable window has no result data. Include a
                # neighboring hour from the same source to expose the empty bucket.
                for delta in (1, -1):
                    neighbor = start + timedelta(hours=delta)
                    row = db.execute(
                        f"SELECT {columns} FROM {table} WHERE ID=? AND MEAS_TYPE=? AND DATASOURCE_ID=? AND CREATE_TIME=?",
                        (site, MEASURE, key, neighbor.strftime("%Y-%m-%d %H:00:00")),
                    ).fetchone()
                    if row and any(v is not None for v in row):
                        samples = (
                            values + list(row) if delta == 1 else list(row) + values
                        )
                        await verify_hour_buckets(
                            gateway, ref, key, min(start, neighbor), samples, hit=False
                        )
                        break
                else:
                    raise AssertionError("No adjacent observed hour for empty bucket")
            else:
                await verify_hour_buckets(gateway, ref, key, start, values, hit=False)
            if not empty and not checked_null:
                await verify_cached_window(gateway, ref, key, start, values)
                checked_null = True
            reasons.append("no_valid_samples" if empty else "insufficient_coverage")
            for stats in (False, True):
                args = (
                    dict(
                        statistics=["count", "min", "max", "mean"], cache_mode="bypass"
                    )
                    if stats
                    else {}
                )
                packet = await gateway(
                    "query_object_series",
                    metric_ref=ref,
                    source_id=key,
                    unavailable="no_valid_samples" if empty else None,
                    partial=None
                    if empty
                    else ("query_partial" if stats else "insufficient_coverage"),
                    return_packet=True,
                    **bounds,
                    **args,
                )
                check_hour(packet, start, key, values, statistics=stats)
        common += await align(
            gateway,
            bounds,
            [(ref, key) for key in readings],
            list(readings.values()),
            reasons,
        )
    assert checked == {key: p["empty"] + p["partial"] for key, p in profiles.items()}
    return dict(
        incomplete_hour_buckets_checked=sum(checked.values()),
        cached_null_minute_verified=checked_null,
        distinct_hours=len(stamps),
        source_hours_checked=sum(checked.values()),
        common_minutes=common,
    )


async def verify_years(call, gateway, ref, empty_ref, db, tables, site):
    tool = "get_metric_availability"
    data = await gateway(
        tool,
        metric_ref=ref,
        start_year=2024,
        end_year=2026,
        partial="missing_annual_partition",
    )
    assert data["scan_complete"] is False and data["missing_tables"] == [TABLE + "2026"]
    assert not data["disconnected_tables"]
    assert (
        data["continuous_coverage_verified"]
        is data["non_null_samples_verified"]
        is False
    )
    assert data["record_interval_seconds"] == data["bucket_seconds"] == 3600
    assert data["native_sample_seconds"] == 60 and data["timezone"] == "Asia/Shanghai"
    assert [row["year"] for row in data["years"]] == [2024, 2025, 2026]
    assert (
        data["years"][-1]["status"] == "partition_missing"
        and not data["years"][-1]["sources"]
    )
    years = []
    checked = 0
    source_keys = None
    for year, table in zip(data["years"][:2], tables, strict=True):
        assert year["source_table"] == TABLE + str(year["year"])
        timeline, profiles = minute_profiles(
            db.execute(
                f"SELECT DATASOURCE_ID,CREATE_TIME,{','.join(MINUTE_FIELDS)} FROM {table} WHERE ID=? AND MEAS_TYPE=?",
                (site, MEASURE),
            ),
            year["year"],
        )
        timeline = dict(sorted(timeline.items()))
        if source_keys is None:
            source_keys = tuple(timeline)
        assert tuple(timeline) == source_keys
        await verify_minutes(call, year["source_table"], site, profiles)
        summaries = compare_annual(year, timeline)
        for summary, key in zip(summaries, timeline, strict=True):
            summary.update(minute_summary(profiles[key]))
        exceptions = await verify_exception_hours(
            gateway, ref, db, table, site, profiles
        )
        years.append(
            dict(year=year["year"], sources=summaries, exception_windows=exceptions)
        )
        selected = min(timeline)
        filtered = await gateway(
            tool,
            metric_ref=ref,
            source_id=selected,
            start_year=year["year"],
            end_year=year["year"],
        )
        assert filtered["scan_complete"] is True and len(filtered["years"]) == 1
        compare_annual(filtered["years"][0], {selected: timeline[selected]})
        (_, a), (_, b) = timeline.values()
        assert a == b and a
        prior = next(left - timedelta(hours=1) for left, _ in a if left.hour)
        values = db.execute(
            f"SELECT {','.join(MINUTE_FIELDS)} FROM {table} WHERE ID=? AND MEAS_TYPE=? AND DATASOURCE_ID=? AND CREATE_TIME=?",
            (site, MEASURE, selected, prior.isoformat(sep=" ")),
        ).fetchone()
        await verify_cached_window(
            gateway,
            ref,
            selected,
            prior.replace(tzinfo=timezone(timedelta(hours=8))),
            values,
            missing_hour=True,
        )
        exceptions["cached_gap_boundary_verified"] = True
        exceptions["cached_hour_buckets_full_and_clipped"] = True
        for left, right in a:
            args = dict(
                start_time=left.isoformat() + "+08:00",
                end_time=right.isoformat() + "+08:00",
            )
            observed = await gateway("discover_metric_sources", metric_ref=ref, **args)
            assert compare_sources(observed, {}) == []
            assert (
                observed["window_start"] == args["start_time"]
                and observed["window_end"] == args["end_time"]
            )
            checked += 1
    empty = await gateway(tool, metric_ref=empty_ref, start_year=2024, end_year=2025)
    assert empty["scan_complete"] is True and len(empty["years"]) == 2
    assert all(
        y["status"] == "no_matching_records" and not y["sources"]
        for y in empty["years"]
    )
    return dict(
        years=years,
        calendar_year_bounds_verified=True,
        interior_empty_windows_verified=checked,
        minute_columns_checked_per_source=60,
        indexed_minute_batches=4,
        continuous_coverage_verified=False,
        source_filter_verified=True,
        missing_partition_partial=True,
    )


async def check_plants(call, gateway, source, grids, units, meta, db):
    owners = reference(meta, db, units)
    assert all(kind == "plant" and grid in grids for kind, _, grid in owners.values())
    sites = {site for _, site, _ in owners.values()}
    assert len(sites) == 51
    assert not meta.execute(
        "SELECT 1 FROM _dg_tables WHERE source_schema=? AND source_table=?",
        (TABLE + "2026").split("."),
    ).fetchone()
    first, prior = await inventory(call, sites, meta, db, 2024)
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

    # Two pinned single-row pages must reproduce the first two definitions.
    listing = "list_object_metrics"
    obj = ref["object_ref"]
    pair = await gateway(listing, object_ref=obj, limit=2)
    head = await gateway(listing, object_ref=obj, limit=1)
    assert head["stable_ordering"] and head["next_offset"] == 1
    page_args = dict(object_ref=obj, limit=1, offset=head["next_offset"])
    tail = await gateway(
        listing, expected_definition_revision=head["definition_revision"], **page_args
    )
    assert len(pair["metrics"]) == 2
    assert head["metrics"] + tail["metrics"] == pair["metrics"]
    assert tail["next_offset"] == pair["next_offset"]
    await gateway(
        listing,
        expected_definition_revision="stale",
        reject="metric_revision_changed",
        **page_args,
    )

    async def unavailable(reason, *, metric_ref, **args):
        # Both routes use the same source mapping. Compare their observable
        # semantics against the known five-minute fixture, not just each other.
        observed = 5 if reason == "no_valid_samples" else 0
        routes = {
            "query_object_series": dict(metric_ref=metric_ref),
            "query_database_series": dict(
                mapping=metric_ref["mapping_id"],
                object_id=metric_ref["object_ref"]["object_id"],
                measurement_id=metric_ref["measurement_id"],
            ),
        }
        for tool, identity in routes.items():
            for stats in ({}, dict(statistics=["count"], cache_mode="bypass")):
                packet = await gateway(
                    tool,
                    unavailable=reason,
                    return_packet=True,
                    **identity,
                    **args,
                    **stats,
                )
                result = packet["data"][0]["result"] if stats else packet
                origin = result["provenance"]
                assert origin["database_mapping"] == metric_ref["mapping_id"]
                assert (
                    origin["source_object_id"] == metric_ref["object_ref"]["object_id"]
                )
                assert origin["source_measurement_id"] == metric_ref["measurement_id"]
                assert origin["source_id"] == args.get("source_id")
                quality = result["calculation"]
                assert quality["expected_points"] == quality["missing_points"] == 5
                assert (
                    quality["invalid_points"] == quality["received_points"] == observed
                )
                assert quality["unobserved_points"] == 5 - observed
                assert quality["valid_points"] == quality["off_grid_points"] == 0

    counts = []
    empty_origins = set()
    complete_bins = []
    indexed = {}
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
        indexed.update(await daily(gateway, window(start), ref, data))
        complete_bins.append(
            await align(
                gateway,
                window(start),
                [(ref, key) for key in readings],
                list(readings.values()),
                [
                    "no_valid_samples" if all(x is None for x in values) else None
                    for values in readings.values()
                ],
            )
        )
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
    empty_site, recovery_site = sorted(sites - {site})[:2]
    empty_ref = await metric(empty_site)
    empty = await gateway(
        "discover_metric_sources", metric_ref=empty_ref, **window(start)
    )
    assert compare_sources(empty, {}) == []
    empty_expected = await daily(gateway, window(start), empty_ref, empty)
    bounds = window(start)
    pair = (bounds["start_time"], bounds["end_time"])
    recovery = await verify_mixed_report(
        gateway,
        metric,
        bounds,
        ref,
        empty_ref,
        await metric(recovery_site),
        {0: indexed[pair], 2: empty_expected[pair]},
    )
    key = min(readings)
    assert (
        await align(
            gateway,
            window(start),
            [(ref, key), (empty_ref, key)],
            [readings[key], None],
            [None, "no_records"],
        )
        == 0
    )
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
    check_assessment(entry, missing)
    indexed.update(await daily(gateway, absent, ref, missing))
    indexed.update(await year_boundary(gateway, ref, db, physical, site))
    assert (
        await align(gateway, absent, [(ref, key)], [None], ["missing_annual_partition"])
        == 0
    )
    return dict(
        annual=await verify_years(
            call, gateway, ref, empty_ref, db, [prior, physical], site
        ),
        coverage_index=await check_index(
            gateway, ref, empty_ref, indexed, empty_expected
        ),
        complete_joint_bins_per_window=complete_bins,
        mixed_report_recovery=recovery,
        daily_cache_hits_verified=7,
        boundary_sample_statuses=["no_records", "unverified"],
        daily_and_historical_assessments_verified=True,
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
        database_and_object_series_quality_verified=True,
        generator_coverage_verified=False,
    )
