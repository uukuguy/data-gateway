"""Replay native evidence and verify WAL invalidation in an isolated Capstone session."""

import asyncio
from contextlib import closing
import json
import sqlite3
from unittest.mock import Mock, patch

from scripts.capstone_sqlite_evidence import EvidenceRevision
from scripts.capstone_join_check import compare_join_counts, join_probes, validate_join_plans

from scripts.check_capstone_native_grants import EXECUTE, PREPARE, PROVIDER, run


async def verify(client, path):
    from epri_query.service import QueryService

    catalog = await client.prepare()
    revision = EvidenceRevision()
    keys = {value["name"]: key for key, value in catalog["tools"].items()}

    async def call(tool, request, ref=None, *, stale=False, busy=False, review=False):
        args = dict(request=request, **(revision.guard() if review else {}))
        if ref:
            args["expected_query_ref"] = ref
        response = await client.call(keys[tool], args, catalog)
        assert not response.get("isError")
        packet = response["structuredContent"]
        assert packet["provenance"]["transaction_snapshot_verified"] is False
        if busy:
            assert packet["status"] == "error" and packet["data"] == {}
            assert packet["error"]["reason"] == "service_busy"
            assert packet["error"]["scope"]["executed"] is False
            return
        if stale:
            assert packet["status"] == "error" and packet["data"] == {}
            error = packet["error"]
            assert error["reason"] == "invalid_request"
            assert error["scope"]["next_action"] == "prepare_again"
            assert response["_meta"]["data-gateway/recovery-tool"] == {
                "name": PREPARE, "operation_role": "query-preflight/1"
            }
            assert error["scope"]["path"] == "/expected_query_ref"
            assert error["scope"]["executed"] is False
            return
        assert packet["status"] == "ok"
        data = packet["data"]
        revision.observe(data)
        if tool == PREPARE:
            assert data["execution_allowed"] and not data["query_executed"]
            return data if review else data["query_ref"]
        assert data["query_executed"] and data["query_ref"] == ref
        assert data["whole_result_returned"] and not data["truncated"]
        assert data["returned_rows"] == len(data["rows"])
        return data if review else data["rows"]

    async def check_join(request, plan):
        base, probe = join_probes(request, plan)
        before = await call(PREPARE, base, review=True)
        checked = await call(PREPARE, probe, review=True)
        validate_join_plans(request, plan, before, checked)
        baseline = await call(EXECUTE, base, before["query_ref"], review=True)
        result = await call(EXECUTE, probe, checked["query_ref"], review=True)
        evidence = compare_join_counts(request, plan, before, checked, baseline, result)
        paired = {**request, **plan["join_review"]["coverage_projection"]}
        combined = await call(PREPARE, paired, review=True)
        assert combined["join_review"]["single_statement_counts"]
        counted = await call(EXECUTE, paired, combined["query_ref"], review=True)
        comparison = counted["join_review"]
        assert comparison["count_status"] == "compared"
        for key in ("missing_base_rows", "missing_nonnull_keys", "base_null_key_rows"):
            assert comparison["base_key_coverage"][key] == evidence[key]
        assert comparison["observed_key_counts"]["t"] == result["join_review"]["observed_key_counts"]["t"]
        return baseline, result, evidence

    raw = dict(table="main.stations", columns=["t.ID", "t.VALUE"], limit=4)
    summary = dict(
        table="main.stations",
        aggregates=[
            {"op": "count", "field": "*", "as": "records"},
            {"op": "count", "field": "t.VALUE", "as": "observed"},
            {"op": "sum", "field": "t.VALUE", "as": "total"},
        ],
    )

    async def interrupted():
        raw_ref = await call(PREPARE, raw)
        total_ref = await call(PREPARE, summary)
        rows = await call(EXECUTE, raw, raw_ref)
        # Simulate queue exhaustion without sleeping for a full service timeout.
        # The real operation wrapper must report that execution never started.
        busy = Mock()
        busy.acquire.return_value = False
        with patch.object(QueryService, "lock", property(lambda _: busy), create=True):
            await call(EXECUTE, summary, total_ref, busy=True)
        busy.acquire.assert_called_once()
        busy.release.assert_not_called()
        return rows, total_ref

    async def check(expected):
        raw_ref = await call(PREPARE, raw)
        total_ref = await call(PREPARE, summary)
        rows = await call(EXECUTE, raw, raw_ref)
        assert rows == await call(EXECUTE, raw, raw_ref)
        assert {row["t.ID"]: row["t.VALUE"] for row in rows} == expected
        values = [r["t.VALUE"] for r in rows if r["t.VALUE"] is not None]
        assert len(rows) == len(expected) and len(values) == 2
        result = await call(EXECUTE, summary, total_ref, review=True)
        assert result["rows"] == [
            dict(records=len(rows), observed=len(values), total=sum(values))
        ]
        counts = result["aggregate_review"]
        assert counts["count_status"] == "ready" and not counts["coverage_verified"]
        assert counts["fields"][0]["result_rows_by_input_state"] == {"some_null": 1}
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
        revision = EvidenceRevision()
        fresh = await check(dict(s1=0, s2=23, s3=None))
        assert all(a != b for a, b in zip(old, fresh, strict=True))
        # Retry only the missing aggregate after a fresh, matching preflight.
        retained, pending_ref = await interrupted()
        retry_ref = await call(PREPARE, summary)
        assert pending_ref == retry_ref
        assert await call(EXECUTE, summary, retry_ref) == [
            dict(
                records=3,
                observed=2,
                total=sum(r["t.VALUE"] for r in retained if r["t.VALUE"] is not None),
            )
        ]

        # Swapping the values changes both records but leaves all three aggregates intact.
        retained, _ = await interrupted()
        writer.execute("UPDATE stations SET VALUE=23-VALUE WHERE VALUE IS NOT NULL")
        try:
            await call(PREPARE, summary)
        except ValueError as exc:
            assert str(exc) == "SQLite source revision changed"
        else:
            raise AssertionError("mixed evidence accepted")
        assert {row["t.ID"]: row["t.VALUE"] for row in retained} == dict(
            s1=0, s2=23, s3=None
        )
        revision = EvidenceRevision()
        await check(dict(s1=23, s2=0, s3=None))

        # Two distinct rows share a group. A left self-join repeats both keys,
        # while the row with no group survives once without a matching peer.
        writer.executescript("""
            ALTER TABLE stations ADD COLUMN TEAM TEXT;
            UPDATE stations SET TEAM='same' WHERE VALUE IS NOT NULL;
        """)
        revision = EvidenceRevision()
        joined = dict(
            table="main.stations",
            joins=[
                dict(
                    table="main.stations",
                    alias="peer",
                    left="t.TEAM",
                    right="peer.TEAM",
                    kind="left",
                )
            ],
            aggregates=[{"op": "sum", "field": "t.VALUE", "as": "total"}],
        )
        plan = await call(PREPARE, joined, review=True)
        coverage = plan["aggregate_review"]
        assert coverage["count_status"] == "append_counts"
        assert [c["field"] for c in coverage["append_counts"]] == ["*", "t.VALUE"]
        assert plan["outputs"] == ["total"]
        risk = plan["join_review"]
        assert (
            risk["duplicate_sensitive_outputs"] == ["total"]
            and not risk["cardinality_verified"]
        )
        hint = risk["base_count_check"]
        assert hint["scope"] == "single_base_key"
        assert not hint["keep_filter_indexes"] and not hint["omit_filter_indexes"]
        baseline, result, proof = await check_join(joined, plan)
        assert baseline["rows"] == [dict(base_rows=3, base_nonnull=3, base_distinct=3)]
        assert proof["missing_base_rows"] == 0 and proof["repeated_joined_key_rows"] == 2
        assert result["join_review"]["observed_key_counts"] == {
            "t": {"null_key_rows": 0, "repeated_nonnull_rows": 2},
            "peer": {"null_key_rows": 1, "repeated_nonnull_rows": 2},
        }
        assert result["rows"][0]["t_distinct"] == baseline["rows"][0]["base_distinct"]
        # An inner join drops one base key even though the total row count increases.
        inner = dict(joined, joins=[dict(joined["joins"][0], kind="inner")])
        inner_plan = await call(PREPARE, inner, review=True)
        assert inner_plan["join_review"]["base_count_check"] == hint
        _, inner_result, proof = await check_join(inner, inner_plan)
        assert proof["missing_base_rows"] == 1 and proof["repeated_joined_key_rows"] == 2
        row = inner_result["rows"][0]
        assert row["joined_rows"] == 4 and row["t_distinct"] == 2
        # Independently confirm why the business sum must not be accepted.
        original, inflated = writer.execute("""
            SELECT (SELECT SUM(VALUE) FROM stations), SUM(t.VALUE)
            FROM stations t LEFT JOIN stations peer ON t.TEAM=peer.TEAM
        """).fetchone()
        assert (original, inflated) == (23, 46)

        # Reuse the authorized table name with a new schema in this disposable DB.
        # Distinct tuples ('a','bc') and ('ab','c') must never collapse to 'abc'.
        writer.executescript("""
            ALTER TABLE stations RENAME TO previous_schema;
            CREATE TABLE stations(A TEXT, B TEXT, PRIMARY KEY(A,B), FOREIGN KEY(A,B) REFERENCES stations(A,B));
            INSERT INTO stations VALUES ('a','bc'),('ab','c'),('a','next'),('z',NULL);
        """)
        revision = EvidenceRevision()
        request = dict(
            table="main.stations",
            joins=[
                dict(
                    table="main.stations",
                    alias="peer",
                    left="t.A",
                    right="peer.A",
                    kind="left",
                )
            ],
        )
        plan = await call(PREPARE, request, review=True)
        review = plan["join_review"]
        assert review["key_check_projection"] is None
        hint = review["base_count_check"]
        assert hint["scope"] == "composite_base_key"
        baseline, result, proof = await check_join(request, plan)
        assert baseline["rows"] == [dict(base_rows=4, base_nonnull=3, base_distinct=3)]
        assert proof["missing_base_rows"] is None and proof["base_null_key_rows"] == 1
        assert proof["missing_nonnull_keys"] == 0 and proof["repeated_joined_key_rows"] == 2
        assert result["rows"] == [dict(joined_rows=6, t_nonnull=5, t_distinct=3)]
        assert result["join_review"]["observed_key_counts"] == {
            "t": dict(null_key_rows=1, repeated_nonnull_rows=2)
        }

        # The second equality belongs in ON, preserving the left row with a null component.
        edge = review["edges"][0]
        assert edge["key_coverage"]["right"]["missing_fields"] == ["peer.B"]
        description = await client.call(
            keys[PROVIDER + "__describe_data_table"],
            dict(table=request["table"], include_foreign_keys=True, **revision.guard()),
            catalog,
        )
        data = description["structuredContent"]["data"]
        revision.observe(data)
        relation, = data["foreign_keys"]
        assert relation["target_table"] == request["joins"][0]["table"]
        pairs = [
            dict(left="t." + pair["source_column"], right="peer." + pair["target_column"])
            for pair in relation["pairs"]
        ]
        full = dict(request, joins=[dict(request["joins"][0], **pairs[0],
                    additional_pairs=pairs[1:], foreign_key_direction="left_to_right")])
        full_plan = await call(PREPARE, full, review=True)
        assert full_plan["query_ref"] != plan["query_ref"]
        full_review = full_plan["join_review"]
        assert full_review["edges"][0]["key_coverage"]["right"]["match"] == "full"
        assert full_review["edges"][0]["confirmed_foreign_key_direction"] == "left_to_right"
        assert not full_review["cardinality_verified"]
        _, full_result, full_proof = await check_join(full, full_plan)
        assert full_result["rows"] == [dict(joined_rows=4, t_nonnull=3, t_distinct=3)]
        assert full_proof["repeated_joined_key_rows"] == 0
        assert full_proof["missing_base_rows"] is None

    return dict(
        composite_key_check_verified=True,
        join_key_check_verified=True,
        inflated_sum_withheld=True,
        scope="isolated_synthetic_sqlite_wal",
        model_called=False,
        matched_raw_replays=3,
        matched_independent_aggregates=4,
        injected_pre_execution_interruptions=2,
        explicit_summary_only_retries=1,
        mixed_revision_blocked_before_retry=True,
        equal_totals_after_row_changes=True,
        stale_bindings_rejected_before_execution=2,
        zero_and_null_distinguished=True,
        transaction_snapshot_verified=False,
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions for acceptance")
    print(json.dumps(asyncio.run(run(evidence_check=verify)), indent=2))
