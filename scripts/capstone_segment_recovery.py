"""Rebuild a synthetic hourly query after a WAL commit without mixing revisions."""

from datetime import datetime
from decimal import Decimal

import pytest

from scripts.capstone_bucket_evidence import check_series_revision
from scripts.capstone_plant_segments import reconcile
from scripts.capstone_plant_daily import ZONE
from scripts.check_capstone_observations import discover_metric


def change_readings(db, path):
    before = path.stat()
    with db:
        for hour, value in [(1, 5), (2, 0), (3, 1)]:
            changed = db.execute(
                "UPDATE H_2025 SET V=? WHERE ID='01' AND MEAS_TYPE='P' AND DATASOURCE_ID='a' AND CREATE_TIME=?",
                (value, f"2025-02-01 0{hour}:00:00"),
            )
            assert changed.rowcount == 1
    after = path.stat()
    assert (before.st_ino, before.st_size, before.st_mtime_ns) == (
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
    )
    assert path.with_name(path.name + "-wal").stat().st_size > 0


def verify_rebuilt(db, args, packet):
    """Use the independent fixture connection, not gateway calculations, as oracle."""
    assert (
        check_series_revision("query_object_series", args, packet)
        == args["metric_ref"]["revision"]
    )
    start, end = [
        datetime.fromisoformat(args[k]).astimezone(ZONE).replace(tzinfo=None)
        for k in ("start_time", "end_time")
    ]
    rows = db.execute(
        "SELECT CREATE_TIME,V FROM H_2025 WHERE ID='01' AND MEAS_TYPE='P' AND DATASOURCE_ID='a' AND CREATE_TIME>=? AND CREATE_TIME<? ORDER BY CREATE_TIME",
        (str(start), str(end)),
    ).fetchall()
    assert len(rows) == (end - start).total_seconds() / 3600
    valid = [(t, Decimal(str(v))) for t, v in rows if v is not None]
    hits = [t for t, v in valid if v > Decimal(str(args["threshold"]))]
    expected = dict(
        count=len(valid), above_count=len(hits), above_days=len({t[:10] for t in hits})
    )
    (entry,) = packet["data"]
    child = entry["result"]
    for key in ("start_time", "end_time", "threshold", "resolution", "statistics"):
        assert entry["query"][key] == args[key]
    ref = args["metric_ref"]
    origin = child["provenance"]
    assert origin["source_object_id"] == ref["object_ref"]["object_id"] == "01"
    assert origin["source_measurement_id"] == ref["measurement_id"] == "P"
    assert origin["database_mapping"] == ref["mapping_id"]
    assert origin["source_id"] == args["source_id"] == "a"
    assert child["provenance"]["source_sample_seconds"] == 3600
    assert child["data"]["unit"] == "MW"
    assert (
        child["status"]
        == packet["status"]
        == ("ok" if len(valid) == len(rows) else "partial")
    )
    assert child["calculation"]["valid_points"] == len(valid)
    assert child["calculation"]["expected_points"] == len(rows)
    assert child["calculation"]["invalid_points"] == len(rows) - len(valid)
    assert child["calculation"]["unobserved_points"] == 0
    (point,) = child["data"]["points"]
    assert (
        point["window_start"] == args["start_time"]
        and point["window_end"] == args["end_time"]
    )
    assert child["data"]["summary"] == point["statistics"] == expected
    return entry


async def recover(db, original, old_left, discover, submit):
    left, right = original
    previous = left["metric_ref"]
    for i, args in enumerate(original):
        failed, receipt = await submit(f"stale-{i}", args)
        assert failed["status"] == "error" and not failed.get("data")
        assert failed["gaps"][0]["reason"] == "metric_revision_changed"
        assert any(p["stage"] == "tool.execute" for p in receipt["phases"])
        assert not any(
            p["stage"] in {"database.read", "statistics.aggregate"}
            for p in receipt["phases"]
        )

    current = await discover_metric(discover)
    assert current["revision"] != previous["revision"]
    assert current == dict(previous, revision=current["revision"])
    source = await discover(
        "discover_metric_sources",
        metric_ref=current,
        start_time=left["start_time"],
        end_time=right["end_time"],
    )
    assert source["source_revision"] == current["revision"]
    (item,) = source["sources"]
    assert item["source_id"] == left["source_id"] == right["source_id"]
    entries = []
    for name, query in [
        ("left", left),
        ("right", right),
        ("whole", dict(left, end_time=right["end_time"])),
    ]:
        args = dict(query, metric_ref=current)
        packet, _ = await submit("refresh-" + name, args)
        entries.append(verify_rebuilt(db, args, packet))
    a, b, whole = entries
    assert old_left["result"]["data"]["summary"] == a["result"]["data"]["summary"]
    assert old_left["result"]["provenance"]["source_revision"] == previous["revision"]
    with pytest.raises(AssertionError, match="segment mismatch: source_revision"):
        reconcile(whole, [old_left, b])
    restored = reconcile(whole, [a, b])
    return dict(
        wal_only_change=True,
        stale_rejections=2,
        old_summary_matches_new_left=True,
        mixed_revision_rejected=True,
        sql_verified_windows=3,
        rebuilt_above_days=restored["distinct_above_days"],
    )
