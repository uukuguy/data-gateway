"""Check three minute windows against SQLite, raw MCP responses and one full call."""

from datetime import datetime
from itertools import pairwise

import pytest

from scripts.capstone_alignment_evidence import check_bins
from scripts.capstone_bucket_evidence import ABSENT, MINUTE, check_series_revision
from scripts.capstone_plant_daily import ZONE, reason
from scripts.capstone_year_boundary import check_raw_points

EDGES = (0, 3, 8, 12)
SOURCES = ("a", "b")
CASES = {
    "one_missing": ([ABSENT] * 5, [1] * 5),
    "one_null": ([0] * 5, [None] * 5),
    "both_missing": ([ABSENT] * 5, [ABSENT] * 5),
    "both_null": ([None] * 5, [None] * 5),
    "disjoint": ([0, None, 0, None, 0], [None, 1, None, 1, None]),
}


def merge_indices(packets):
    """Only accept the documented sample gaps in this two-source experiment."""
    if not packets:
        raise ValueError("Alignment body required")
    allowed = {
        "ok": [set()],
        "partial": [{"insufficient_coverage"}],
        "unavailable": [{"no_records"}, {"no_valid_samples"}],
    }
    merged = []
    offset = 0
    for packet in packets:
        data = packet.get("data")
        if packet.get("status") not in ("ok", "partial") or not data:
            raise ValueError("Alignment body required")
        coverage = data["common_coverage"]
        size = coverage["total_bins"]
        if type(size) is not int or size <= 0 or len(data["series"]) != 2:
            raise ValueError("Missing bins or sources")
        common = set(range(size))
        for item in data["series"]:
            reasons = {gap["reason"] for gap in item["gaps"]}
            if reasons not in allowed.get(item["source_status"], []):
                raise ValueError("Source evidence unavailable")
            if len(item["bins"]) != size:
                raise ValueError("Incomplete bin list")
            complete = {i for i, b in enumerate(item["bins"]) if b["complete"]}
            if item["source_status"] == "unavailable" and complete:
                raise ValueError("Unavailable source marked complete")
            common.intersection_update(complete)
        if sorted(common) != coverage["complete_bin_indices"]:
            raise ValueError("Common positions disagree")
        merged.extend(offset + i for i in sorted(common))
        offset += size
    return merged


def seed_gaps(db):
    with db:
        for hour, case in enumerate(CASES.values(), 1):
            start = datetime(2025, 2, 1, hour)
            for source, middle in zip(SOURCES, case, strict=True):
                values = [1, 0, 2, *middle, 3, 0, 4, 1]
                db.executemany(
                    "INSERT INTO H_2025 VALUES('01','P',?,?,?)",
                    [
                        (source, str(start + i * MINUTE), v)
                        for i, v in enumerate(values)
                        if v is not ABSENT
                    ],
                )


def samples(db, start):
    streams = []
    for source in SOURCES:
        origin = start.replace(tzinfo=None)
        rows = db.execute(
            "SELECT CREATE_TIME,V FROM H_2025 WHERE ID='01' AND MEAS_TYPE='P' AND DATASOURCE_ID=? AND CREATE_TIME>=? AND CREATE_TIME<? ORDER BY CREATE_TIME",
            (source, str(origin), str(origin + EDGES[-1] * MINUTE)),
        )
        stream = [ABSENT] * EDGES[-1]
        for stamp, value in rows:
            i, rem = divmod(datetime.fromisoformat(stamp) - origin, MINUTE)
            assert not rem and 0 <= i < len(stream) and stream[i] is ABSENT
            stream[i] = value
        streams.append(stream)
    return streams


async def verify_gaps(db, ref, submit, raw, lose):
    from grid_database.database import access

    reports = {}
    for hour, (case, expected) in enumerate(CASES.items(), 1):
        start = datetime(2025, 2, 1, hour, tzinfo=ZONE)
        streams = samples(db, start)
        assert tuple(v[3:8] for v in streams) == expected
        queries = [dict(metric_ref=ref, source_id=s) for s in SOURCES]
        segments = []
        for i, (a, b) in enumerate([*pairwise(EDGES), (EDGES[0], EDGES[-1])]):
            left = start + a * MINUTE
            bounds = dict(
                start_time=left.isoformat(), end_time=(start + b * MINUTE).isoformat()
            )
            args = dict(queries=queries, bin_seconds=60, **bounds)
            if i == 1 and case == "one_missing":
                receipt = await lose(args)
                with pytest.raises(ValueError, match="body required"):
                    merge_indices([receipt])
            if i == 1 and case == "one_null":
                # Force an actual read error below the alignment service for source A.
                original = access._chunks

                def fault(*params, **kw):
                    if params[4] == "a":
                        raise OSError("synthetic source failure")
                    return original(*params, **kw)

                with pytest.MonkeyPatch.context() as patch:
                    patch.setattr(access, "_chunks", fault)
                    _, failed = await submit("read-error", args)
                assert failed["status"] == "partial"
                source = failed["data"]["series"][0]
                assert source["source_status"] == "error"
                assert source["gaps"][0]["reason"] == "source_read_error"
                assert not failed["data"]["common_coverage"]["complete_bin_indices"]
                with pytest.raises(ValueError, match="Source evidence unavailable"):
                    merge_indices([failed])
            _, packet = await submit(f"gap-{hour}-{i}", args)
            if i == 1 and case == "one_null":
                assert (
                    packet["provenance"]["request_id"]
                    != failed["provenance"]["request_id"]
                )
                assert (
                    packet["data"]["common_coverage"]
                    == failed["data"]["common_coverage"]
                )
                restored = packet["data"]["series"][0]
                assert restored["source_status"] == "ok"
                assert all(
                    row["complete"] and row["mean"] == 0 for row in restored["bins"]
                )
            check_series_revision("align_object_metrics", args, packet)
            windows = [v[a:b] for v in streams]
            reasons = [reason(v) for v in windows]
            assert packet["status"] == ("partial" if any(reasons) else "ok")
            check_bins(
                packet["data"], queries, windows, reasons, size=b - a, start=left
            )
            if i == 1:
                for query, values, gap in zip(queries, windows, reasons, strict=True):
                    request = dict(**query, **bounds)
                    series = await raw(request)
                    check_series_revision("query_object_series", request, series)
                    quality = series["calculation"]
                    assert quality["unobserved_points"] == values.count(ABSENT)
                    assert quality["invalid_points"] == values.count(None)
                    assert quality["expected_points"] == len(values)
                    assert quality["valid_points"] == sum(
                        v is not ABSENT and v is not None for v in values
                    )
                    assert series["provenance"]["source_id"] == query["source_id"]
                    if gap:
                        assert series["gaps"][0]["reason"] == gap
                    if gap in ("no_records", "no_valid_samples"):
                        assert series["status"] == "unavailable" and not series["data"]
                    else:
                        assert series["status"] == ("partial" if gap else "ok")
                        check_raw_points(
                            series["data"], left, query["source_id"], values, "MW"
                        )
            segments.append(packet)
        whole = segments.pop()
        indices = merge_indices(segments)
        assert indices == merge_indices([whole]) == [0, 1, 2, 8, 9, 10, 11]
        for n, item in enumerate(whole["data"]["series"]):
            assert item["bins"] == [
                row for p in segments for row in p["data"]["series"][n]["bins"]
            ]
        reports[case] = dict(
            reasons=[reason(v) for v in expected],
            middle_common_bins=0,
            whole_complete_indices=indices,
        )
    return reports
