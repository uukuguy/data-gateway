"""Replay native evidence and verify WAL invalidation in an isolated Capstone session."""

import asyncio
from contextlib import closing
import json
import sqlite3

from scripts.check_capstone_native_grants import EXECUTE, PREPARE, run


async def verify(client, path):
    catalog = await client.prepare()
    keys = {value["name"]: key for key, value in catalog["tools"].items()}

    async def call(tool, request, ref=None, *, stale=False):
        args = dict(request=request)
        if ref:
            args["expected_query_ref"] = ref
        response = await client.call(keys[tool], args, catalog)
        assert not response.get("isError")
        packet = response["structuredContent"]
        assert packet["provenance"]["transaction_snapshot_verified"] is False
        if stale:
            assert packet["status"] == "error" and packet["data"] == {}
            error = packet["error"]
            assert error["reason"] == "invalid_request"
            assert error["message"] == "Query or source changed; prepare again"
            assert error["scope"]["executed"] is False
            return
        assert packet["status"] == "ok"
        data = packet["data"]
        if tool == PREPARE:
            assert data["execution_allowed"] and not data["query_executed"]
            return data["query_ref"]
        assert data["query_executed"] and data["query_ref"] == ref
        assert data["whole_result_returned"] and not data["truncated"]
        assert data["returned_rows"] == len(data["rows"])
        return data["rows"]

    raw = dict(table="main.stations", columns=["t.ID", "t.VALUE"], limit=4)
    summary = dict(
        table="main.stations",
        aggregates=[
            {"op": "count", "field": "*", "as": "records"},
            {"op": "count", "field": "t.VALUE", "as": "observed"},
            {"op": "sum", "field": "t.VALUE", "as": "total"},
        ],
    )

    async def check(expected):
        raw_ref = await call(PREPARE, raw)
        total_ref = await call(PREPARE, summary)
        rows = await call(EXECUTE, raw, raw_ref)
        assert rows == await call(EXECUTE, raw, raw_ref)
        assert {row["t.ID"]: row["t.VALUE"] for row in rows} == expected
        values = [r["t.VALUE"] for r in rows if r["t.VALUE"] is not None]
        assert len(rows) == len(expected) and len(values) == 2
        assert await call(EXECUTE, summary, total_ref) == [
            dict(records=len(rows), observed=len(values), total=sum(values))
        ]
        return raw_ref, total_ref

    with closing(sqlite3.connect(path, isolation_level=None)) as writer:
        writer.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA wal_autocheckpoint=0;
            ALTER TABLE stations ADD COLUMN VALUE INTEGER;
            UPDATE stations SET VALUE=0;
            INSERT INTO stations VALUES('s2', 15), ('s3', NULL);
            PRAGMA wal_checkpoint(TRUNCATE);
        """)
        old = await check(dict(s1=0, s2=15, s3=None))
        before = path.stat()
        writer.execute("UPDATE stations SET VALUE=23 WHERE ID='s2'")
        after = path.stat()
        assert (before.st_size, before.st_mtime_ns) == (
            after.st_size,
            after.st_mtime_ns,
        )
        for request, ref in zip((raw, summary), old, strict=True):
            await call(EXECUTE, request, ref, stale=True)
        fresh = await check(dict(s1=0, s2=23, s3=None))
        assert all(a != b for a, b in zip(old, fresh, strict=True))
    return dict(
        scope="isolated_synthetic_sqlite_wal",
        model_called=False,
        matched_raw_replays=2,
        matched_independent_aggregates=2,
        stale_bindings_rejected_before_execution=2,
        zero_and_null_distinguished=True,
        transaction_snapshot_verified=False,
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions for acceptance")
    print(json.dumps(asyncio.run(run(evidence_check=verify)), indent=2))
