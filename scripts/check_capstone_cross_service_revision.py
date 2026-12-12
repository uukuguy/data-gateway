"""Verify SQLite evidence across independent native providers via Capstone HTTP."""

import asyncio
from contextlib import closing
import json
import sqlite3

from scripts.check_capstone_catalog import fingerprint
from scripts.check_capstone_native_grants import EXECUTE, PREPARE, run
from scripts.check_capstone_services import check_origin
from scripts.capstone_sqlite_evidence import EvidenceRevision, watch_sqlite

FIND = "epri-catalog__find_business_objects"


async def verify(client, path):
    catalog = await client.prepare()
    keys = {tool["name"]: key for key, tool in catalog["tools"].items()}

    def companions(name):
        tool = catalog["tools"][keys[name]]
        return tool["progressive"]["capability"]["semantics"]["companion_tools"]

    assert companions(PREPARE) == [EXECUTE]
    assert set(companions(FIND)) == {
        "epri-catalog__get_business_object",
        "epri-catalog__find_related_objects",
    }
    assert "epri-catalog__list_object_metrics" not in keys
    executions = 0
    # Deliberately wrong environment before the fixture table even exists.
    for name, args in (
        (FIND, dict(object_type="grid", object_id="g1")),
        (PREPARE, dict(request=dict(table="main.SG_CON_PWRGRID_B", columns=["t.ID"]))),
        (EXECUTE, dict(request=dict(table="main.SG_CON_PWRGRID_B", columns=["t.ID"]))),
    ):
        reply = await client.call(
            keys[name], dict(args, expected_data_environment="live_production"), catalog
        )
        assert not reply.get("isError")
        packet = reply["structuredContent"]
        assert packet["status"] == "error" and packet["data"] == {}
        assert packet["error"]["reason"] == "data_environment_mismatch"
        assert packet["error"]["scope"]["executed"] is False
        assert packet["error"]["scope"]["source_accessed"] is False
        assert packet["provenance"]["data_environment"] == "synthetic"

        for field in ("service", "source"):
            guard = {"expected_" + field + "_sha256": fingerprint("replacement")}
            reply = await client.call(
                keys[name],
                dict(args, expected_data_environment="synthetic", **guard),
                catalog,
            )
            packet = reply["structuredContent"]
            assert not reply.get("isError") and packet["status"] == "error"
            assert packet["data"] == {}
            assert packet["error"]["reason"] == field + "_instance_mismatch"
            assert packet["error"]["scope"]["executed"] is False
            assert packet["error"]["scope"]["source_accessed"] is False

    async def call(pin, name, **arguments):
        nonlocal executions
        if name == EXECUTE:
            executions += 1
        reply = await client.call(
            keys[name],
            dict(
                arguments,
                expected_data_environment="synthetic",
                expected_source_sha256=fingerprint("synthetic"),
                expected_service_sha256=fingerprint(
                    "fixture-catalog" if name == FIND else "fixture-query"
                ),
            ),
            catalog,
        )
        assert not reply.get("isError")
        packet = reply["structuredContent"]
        check_origin(
            packet,
            "synthetic",
            "fixture-catalog" if name == FIND else "fixture-query",
            environment="synthetic",
        )
        assert packet["status"] == "ok"
        data = packet["data"]
        pin.observe(data)
        return data

    async def lookup(pin):
        page = await call(pin, FIND, object_type="grid", object_id="g1")
        assert page["next_offset"] is None
        (entry,) = page["objects"]
        return entry

    async def match(pin, entry):
        request = dict(
            table=entry["source_evidence"]["table"],
            columns=["t.ID", "t.NAME"],
            filters=[
                dict(field="t.ID", op="eq", value=entry["object_ref"]["object_id"])
            ],
            limit=2,
        )
        plan = await call(pin, PREPARE, request=request)
        assert plan["execution_allowed"] and not plan["query_executed"]
        result = await call(
            pin, EXECUTE, request=request, expected_query_ref=plan["query_ref"]
        )
        assert result["query_ref"] == plan["query_ref"] and result["query_executed"]
        assert result["whole_result_returned"] and not result["truncated"]
        assert result["rows"] == [{"t.ID": "g1", "t.NAME": entry["name"]}]

    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA wal_autocheckpoint=0;
            CREATE TABLE SG_CON_PWRGRID_B(ID TEXT PRIMARY KEY, NAME TEXT, PARENT_ID TEXT);
            INSERT INTO SG_CON_PWRGRID_B VALUES('g1','North',NULL),('g2','South','g1');
            PRAGMA wal_checkpoint(TRUNCATE);
        """)
        pin = EvidenceRevision()
        before = await lookup(pin)
        await match(pin, before)
        original = path.stat()
        # Change only the other object. Even a perfect key/name match for g1
        # cannot prove the directory and query still used the same revision.
        db.execute("UPDATE SG_CON_PWRGRID_B SET NAME='East' WHERE ID='g2'")
        assert path.stat().st_mtime_ns == original.st_mtime_ns
        try:
            await match(pin, before)
        except ValueError as exc:
            assert str(exc) == "SQLite source revision changed"
        else:
            raise AssertionError("stale directory accepted")
        assert executions == 1
        # Start with a local independent read before either provider returns.
        with watch_sqlite("synthetic", path) as fresh:
            with closing(
                sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
            ) as reader:
                reference = reader.execute(
                    "SELECT ID, NAME FROM SG_CON_PWRGRID_B WHERE ID='g1'"
                ).fetchone()
            after = await lookup(fresh)
            assert after == before
            assert (after["object_ref"]["object_id"], after["name"]) == reference
            await match(fresh, after)
        assert executions == 2

        # Even when all provider calls succeeded, a commit before finalization
        # must stop the report from certifying mixed independent evidence.
        try:
            with watch_sqlite("synthetic", path) as final:
                assert await lookup(final) == before
                await match(final, before)
                db.execute("UPDATE SG_CON_PWRGRID_B SET NAME='West' WHERE ID='g2'")
        except ValueError as exc:
            assert str(exc) == "SQLite source revision changed"
        else:
            raise AssertionError("stale final receipt accepted")
        assert executions == 3

    return dict(
        scope="isolated_synthetic_sqlite_wal",
        model_called=False,
        environment_rejections_before_access=3,
        identity_rejections_before_access=6,
        distinct_service_instances=2,
        matching_directory_queries=executions,
        independent_read_verified=True,
        late_commit_blocked_receipt=True,
        unchanged_target_object=True,
        mixed_version_rejected_at_preflight=True,
        mixed_version_executions=0,
        shared_transaction_verified=False,
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions for acceptance")
    print(
        json.dumps(asyncio.run(run(evidence_check=verify, with_catalog=True)), indent=2)
    )
