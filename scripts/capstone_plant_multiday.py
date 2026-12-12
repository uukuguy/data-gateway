"""Check three-day MW summaries around whole days without hourly records."""

from datetime import datetime
from math import fsum, isclose
import re

from scripts.capstone_alignment_evidence import compare_sources
from scripts.capstone_bucket_evidence import ABSENT, MINUTE, check_buckets
from scripts.capstone_year_boundary import MINUTE_FIELDS
from scripts.capstone_plant_columns import verify_columns
from scripts.capstone_plant_gap_alignment import verify_gap_alignment
from scripts.capstone_plant_extrema import native_minutes, verify_extrema
from scripts.capstone_plant_thresholds import (
    WITH_THRESHOLD,
    observed_boundaries,
    check_threshold,
    verify_upper_boundary,
)
from scripts.capstone_plant_segments import verify_segments
from scripts.capstone_plant_lookback import verify_lookback
from scripts.capstone_plant_daily import DAY, ZONE, sql_means

SIZE = 1440


def gap_windows(stamps):
    """Bracket each single interior empty day and the start of an empty year tail."""
    dates = sorted({t.date() for t in stamps})
    for left, right in zip(dates, dates[1:]):
        if right - left == 2 * DAY:
            yield "interior", datetime.combine(left, datetime.min.time(), ZONE)
    last = dates[-1]
    if (last + DAY).year == last.year and last - DAY in dates:
        yield "tail", datetime.combine(last - DAY, datetime.min.time(), ZONE)


def daily_weights(points, summary, sql):
    assert len(points) == 3
    counts = [point["count"] for point in points]
    assert counts.count(0) == 1 and sum(counts) == sql[0] == summary["count"]
    assert all((p["mean"] is None) == (p["count"] == 0) for p in points)
    observed = [p for p in points if p["count"]]
    weighted = fsum(p["count"] * p["mean"] for p in observed) / sum(counts)
    for value in (weighted, summary["mean"]):
        assert isclose(value, sql[1], rel_tol=1e-12, abs_tol=1e-12)
    equal = fsum(p["mean"] for p in observed) / len(observed)
    return dict(
        daily_valid_minutes=counts,
        valid_minutes=sum(counts),
        equal_day_mean_differs=not isclose(equal, sql[1], rel_tol=1e-12, abs_tol=1e-12),
        weighted_mean_matches_sql=True,
    )


def check_report(report, ref, edges, samples, *, hit):
    assert report["all_windows_queried"] and not report["sources_merged"]
    assert report["incomplete_windows"] == []
    saved = {}
    for i, (item, left, right) in enumerate(
        zip(report["items"], edges[:-1], edges[1:], strict=True)
    ):
        key = (left.isoformat(), right.isoformat())
        assert (item["start_time"], item["end_time"]) == key
        assert item["metric_ref"] == ref and item["cache_hit"] is hit
        assert item["query_index"] == 0
        assert item["cache_written"] is (not hit) and item["index_written"] is (not hit)
        result = item["result"]
        assert result["status"] == "ok"
        day = {k: v[i * SIZE : (i + 1) * SIZE] for k, v in samples.items()}
        present = {k: v for k, v in day.items() if v.count(ABSENT) != SIZE}
        counts = compare_sources(result["data"], present, size=SIZE)
        status = (
            "no_records"
            if not counts
            else "complete"
            if min(counts) == SIZE
            else "incomplete"
        )
        assert item["assessment"] == dict(
            scan_complete=True,
            sample_status=status,
            reported_sources=len(counts),
            complete_sources=counts.count(SIZE),
        )
        identity = item["observation_ref"]
        assert isinstance(identity, str) and identity
        saved[key] = dict(observation_ref=identity, result=result)
    assert len({x["observation_ref"] for x in saved.values()}) == 3
    return saved


def window_samples(db, table, ref, keys, start, days):
    assert re.fullmatch(r"t_[a-f0-9]+", table)
    assert (start + (days - 1) * DAY).year == start.year
    rows = db.execute(
        f"SELECT CREATE_TIME,DATASOURCE_ID,{','.join(MINUTE_FIELDS)} FROM {table} WHERE ID=? AND MEAS_TYPE=? AND CREATE_TIME>=? AND CREATE_TIME<?",
        (
            ref["object_ref"]["object_id"],
            ref["measurement_id"],
            str(start.replace(tzinfo=None)),
            str((start + days * DAY).replace(tzinfo=None)),
        ),
    )
    samples = {key: [ABSENT] * (SIZE * days) for key in keys}
    for stamp, key, *values in rows:
        pos, remainder = divmod(
            datetime.fromisoformat(stamp) - start.replace(tzinfo=None), MINUTE
        )
        assert not remainder and 0 <= pos < days * SIZE and pos % 60 == 0
        assert len(values) == 60 and samples[key][pos] is ABSENT
        samples[key][pos : pos + 60] = values
    return samples


async def verify_multiday(
    gateway, ref, db, table, timeline, indexed, call, source_table
):
    assert re.fullmatch(r"t_[a-f0-9]+", table)
    keys = tuple(timeline)
    assert timeline[keys[0]][0] == timeline[keys[1]][0]
    results = []
    for kind, start in gap_windows(timeline[keys[0]][0]):
        edges = [start + i * DAY for i in range(4)]
        bounds = dict(start_time=start.isoformat(), end_time=edges[-1].isoformat())
        samples = window_samples(db, table, ref, keys, start, 3)
        expected_positions = len(samples[keys[0]]) - samples[keys[0]].count(ABSENT)
        sql = sql_means(
            db, table, ref, keys, start, expected_positions=expected_positions, days=3
        )
        columns = await verify_columns(call, source_table, ref, start, samples, sql)
        streams = await native_minutes(call, source_table, ref, start, samples)
        for mode in ("refresh", "use"):
            report = await gateway(
                "get_metric_coverage_report",
                queries=[dict(metric_ref=ref)],
                cache_mode=mode,
                **bounds,
            )
            saved = check_report(report, ref, edges, samples, hit=mode == "use")
            if mode == "refresh":
                assert not indexed.keys() & saved.keys()
                indexed.update(saved)
            else:
                assert all(indexed[k] == v for k, v in saved.items())
        summaries = []
        previous = None
        for key, expected in zip(keys, sql, strict=True):
            median, maximum = observed_boundaries(streams[key])
            packet = await gateway(
                "query_object_series",
                metric_ref=ref,
                source_id=key,
                statistics=WITH_THRESHOLD,
                threshold=float(median),
                resolution="day",
                cache_mode="bypass",
                partial="query_partial",
                return_packet=True,
                **bounds,
            )
            check_buckets(packet, key, start, samples[key], "day", edges, hit=False)
            bucketed = packet["data"][0]["result"]
            data = bucketed["data"]
            whole = await gateway(
                "query_object_series",
                metric_ref=ref,
                source_id=key,
                statistics=WITH_THRESHOLD,
                threshold=float(median),
                cache_mode="bypass",
                partial="query_partial",
                **bounds,
            )
            assert (
                packet["data"][0]["query"]["threshold"]
                == whole[0]["query"]["threshold"]
                == float(median)
            )
            direct = whole[0]["result"]
            assert (
                direct["status"] == "partial"
                and direct["provenance"]["source_id"] == key
            )
            for field in (
                "expected_points",
                "valid_points",
                "received_points",
                "invalid_points",
                "unobserved_points",
                "missing_points",
                "duplicate_records",
                "off_grid_points",
            ):
                assert direct["calculation"][field] == bucketed["calculation"][field]
            assert direct["data"] == data["summary"]
            result = daily_weights(
                [p["statistics"] for p in data["points"]], data["summary"], expected
            )
            assert result["daily_valid_minutes"][1 if kind == "interior" else 2] == 0
            result["extrema"] = await verify_extrema(
                gateway, ref, key, start, streams[key], data["summary"], data["unit"]
            )
            result["test_boundaries"] = dict(
                lower_median=check_threshold(data, start, streams[key], median),
                maximum=await verify_upper_boundary(
                    gateway, ref, key, streams[key], edges, maximum
                ),
            )
            result["split_day"] = await verify_segments(
                gateway, ref, key, streams[key], edges, median, packet["data"][0]
            )
            spans = result["extrema"]["consecutive"]["min"]["stretches"]
            if (
                spans[0]["before"] == "window_edge"
                and spans[0]["after"] == "missing_row"
                and len(spans) > 1
            ):
                if previous is None:
                    assert (start - DAY).year == start.year
                    before = window_samples(db, table, ref, keys, start - DAY, 1)
                    previous = await native_minutes(
                        call, source_table, ref, start - DAY, before
                    )
                result["minimum_lookback"] = await verify_lookback(
                    gateway, ref, start, streams, previous, key, data["unit"]
                )
                lookback = result["minimum_lookback"]
                lookback["gap_alignment"] = await verify_gap_alignment(
                    gateway, ref, start, streams, key, lookback["in_window_minutes"]
                )
            summaries.append(result)
        for summary, column in zip(summaries, columns, strict=True):
            assert summary["valid_minutes"] == column["valid_minutes"]
            summary["native_columns"] = column
        results.append(
            dict(
                empty_day_location=kind, sources=summaries, direct_summary_verified=True
            )
        )
    assert results
    return results
