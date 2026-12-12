"""Use a disposable SQLite source to check recovery without a Capstone checkout."""

import asyncio
from contextlib import closing
from copy import deepcopy
import sqlite3

import pytest

from scripts.capstone_segment_recovery import change_readings, verify_rebuilt
from scripts.capstone_plant_segments import reconcile
from scripts.check_capstone_observations import discover_metric, fixture
from scripts.check_capstone_segment_receipts import arguments, EDGES


def test_same_counts_cannot_bridge_wal_change(tmp_path):
    gateway = fixture(tmp_path)
    path = tmp_path / "source.sqlite"

    async def discover(tool, **args):
        packet = getattr(gateway, tool)(**args)
        assert packet["status"] == "ok"
        return packet["data"]

    with closing(sqlite3.connect(path)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        writer.execute("PRAGMA wal_autocheckpoint=0")
        with writer:
            writer.executemany(
                "INSERT INTO H_2025 VALUES('01','P','a',?,?)",
                [(f"2025-02-01 0{i}:00:00", i + 1) for i in range(1, 4)],
            )
        old = asyncio.run(discover_metric(discover))
        left = arguments(old, 0)
        prior = verify_rebuilt(writer, left, gateway.query_object_series(**left))
        change_readings(writer, path)
        for i in (0, 1):
            denied = gateway.query_object_series(**arguments(old, i))
            assert denied["status"] == "error" and not denied.get("data")
            assert denied["gaps"][0]["reason"] == "metric_revision_changed"

        ref = asyncio.run(discover_metric(discover))
        assert old["revision"] != ref["revision"]
        queries = [
            arguments(ref, 0),
            arguments(ref, 1),
            dict(arguments(ref, 0), end_time=EDGES[-1]),
        ]
        packets = [gateway.query_object_series(**args) for args in queries]
        a, b, whole = [
            verify_rebuilt(writer, args, packet)
            for args, packet in zip(queries, packets, strict=True)
        ]
        assert prior["result"]["data"]["summary"] == a["result"]["data"]["summary"]
        with pytest.raises(AssertionError, match="segment mismatch: source_revision"):
            reconcile(whole, [prior, b])
        assert reconcile(whole, [a, b])["distinct_above_days"] == 1
        for path_parts, bad in [
            (("provenance", "source_revision"), old["revision"]),
            (("data", 0, "result", "provenance", "source_revision"), old["revision"]),
            (("data", 0, "result", "provenance", "source_id"), "b"),
            (("data", 0, "result", "data", "summary", "above_count"), 3),
            (("data", 0, "result", "data", "points", 0, "window_end"), EDGES[1]),
            (("data", 0, "result", "calculation", "invalid_points"), 0),
        ]:
            altered = deepcopy(packets[-1])
            target = altered
            for part in path_parts[:-1]:
                target = target[part]
            target[path_parts[-1]] = bad
            with pytest.raises(AssertionError):
                verify_rebuilt(writer, queries[-1], altered)
