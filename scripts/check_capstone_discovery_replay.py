"""Exercise fragment-only discovery through guarded execution on fresh synthetic schemas."""

import asyncio
from contextlib import closing
import json
from secrets import token_hex
import sqlite3
import sys

import pytest

from scripts.build_capstone_field_check import build
from scripts.capstone_sqlite_evidence import watch_sqlite
from scripts.check_capstone_catalog import fingerprint
from scripts.check_capstone_native_grants import first_query, run
from scripts.check_capstone_pair import resolve_pair
from scripts.check_capstone_schema import discover, receipt
from scripts.check_capstone_sources import check_sources


async def compare_offline(root, preflight, packet, reference):
    """Run the shipped archive on private files inside this disposable fixture."""
    app = root / "check.pyz"
    build(app)
    args = []
    for key, body in (
        ("preflight", preflight),
        ("result", packet),
        ("reference", reference),
    ):
        target = root / (key + ".json")
        target.write_text(json.dumps(body, allow_nan=False))
        args.extend(["--" + key, target])

    async def check(expected):
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-S",
            app,
            "compare",
            *args,
            cwd=root,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        assert not stderr and proc.returncode == (2 if expected else 0)
        report = json.loads(stdout)
        assert report["stop_reason"] == expected and report["aggregate_matched"] is (
            expected is None
        )
        assert report["window_counts_matched"] is (expected is None)
        for flag in (
            "production_verified",
            "coverage_verified",
            "business_semantics_verified",
            "gateway_contacted",
            "query_executed_by_checker",
            "independent_source_verified",
        ):
            assert report[flag] is False

    await check(None)
    # Removing a NULL preserves the sum and the non-null count.
    reduced = dict(
        reference, rows=[row for row in reference["rows"] if row[1] is not None]
    )
    (root / "reference.json").write_text(json.dumps(reduced))
    await check("record_count_mismatch")


async def verify(root, token, client, path, gate, reads):
    from epri_query.service import QueryService
    from epri_catalog.service import CatalogService
    from scripts.check_capstone_services import NativeCallAudit

    bindings = {
        (provider, provider + "__" + native): native
        for provider, service_class in (
            ("epri-query", QueryService),
            ("epri-catalog", CatalogService),
        )
        for native in service_class.tools
    }
    audit = NativeCallAudit(client.call, bindings)
    client.call = audit.call
    baseline = await check_sources(client, "synthetic")
    catalog = await client.prepare()
    status, pair = await resolve_pair(
        client,
        catalog,
        baseline,
        "synthetic",
        require_source_revision=True,
        expected_driver="sqlite",
    )
    assert status == "ok", status
    directory, (route, source, service, constraints) = pair
    assert all(row["require_read_constraints"] for row in baseline["descriptions"])
    assert any(row.get("require_query_ref") is True for row in baseline["descriptions"])

    # The oracle knows the physical names. The discovery request knows only
    # fragments; no database identifier is taken from a local business fixture.
    table = "probe_" + token_hex(6)
    numeric, stamp = "value_actual_" + token_hex(4), "time_observed_" + token_hex(4)
    bounds = ["2024-01-01", "2024-02-01"]
    rows = [[bounds[0], 2], [bounds[0], 2], ["2024-01-03", None], ["2024-01-04", -4]]
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(f"CREATE TABLE {table}({numeric} REAL, {stamp} TIMESTAMP)")
        db.executemany(
            f"INSERT INTO {table} VALUES(?,?)",
            [(v, t) for t, v in rows] + [(99, bounds[1])],
        )
        for i in range(6):
            db.execute(f"CREATE TABLE {table}_{i}(unrelated INTEGER)")
        db.execute(
            f"CREATE TABLE {table}_text(value_a REAL, value_b INTEGER, time_c TEXT)"
        )

    source_id, service_id = fingerprint(source), fingerprint(service)

    async def probe(**options):
        status, schema = await discover(
            client,
            baseline,
            "synthetic",
            source_id,
            service_id,
            "sqlite",
            numeric_field="value_",
            time_field="time_",
            **options,
        )
        return receipt(
            status, schema, verify_synthetic=options.get("verify_synthetic", False)
        )

    with watch_sqlite(source, path) as local:
        reference = dict(
            source_sha256=source_id,
            service_sha256=service_id,
            source_revision=local.guard()["expected_source_revision"],
            table="main." + table,
            numeric_field=numeric,
            time_field=stamp,
            op="sum",
            window=bounds,
            rows=rows,
        )
        reviewed = await probe()
        assert reviewed["stop_reason"] is None and reviewed["candidates_checked"] == 2
        assert reviewed["table_sha256"] == fingerprint(reference["table"])
        assert reviewed["field_bindings_sha256"] == fingerprint(
            dict(numeric=numeric, time=stamp)
        )
        assert not reads
        options = dict(
            preflight="sum",
            window=bounds,
            schema_receipt=reviewed,
            verify_synthetic=True,
        )
        # Hold the detail call open until the other provider has replied.
        async with first_query(probe(**options, reference=reference), gate) as task:
            reply = await client.call(directory[0][0], {}, catalog)
            assert (
                reply["structuredContent"]["data"]["service_instance"] == directory[2]
            )
            assert not task.done()
            with pytest.raises(ValueError, match="unfinished|incomplete"):
                audit.verify_file(root / "calls.jsonl")
        result = task.result()
        assert result["stop_reason"] is None and result["reference_rows_matched"]
        assert result["evidence_binding"]["schema_receipt_sha256"] == fingerprint(
            reviewed
        )
        assert (
            result["same_source_recomputed"]
            and not result["independent_source_verified"]
        )
        assert result["result_state"] == "zero" and (
            result["records"],
            result["observed"],
        ) == (4, 3)
        assert len(reads) == 2
        # A same-count, same-sum substitution must stop after the detail read.
        changed = [[bounds[0], 1], [bounds[0], 3], *rows[2:]]
        mismatch = await probe(**options, reference=dict(reference, rows=changed))
        assert mismatch["stop_reason"] == "reference_rows_mismatch"
        assert not mismatch["same_source_recomputed"] and len(reads) == 3

    with closing(sqlite3.connect(path)) as db, db:
        db.execute(f"ALTER TABLE {table} ADD COLUMN extra TEXT")
    stale = await probe(**options, reference=reference)
    assert stale["stop_reason"] == "schema_receipt_mismatch" and len(reads) == 3
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(f"ALTER TABLE {table} ADD COLUMN value_other REAL")
        db.execute(f"ALTER TABLE {table} ADD COLUMN time_other TIMESTAMP")
    ambiguous = await probe(**options, reference=reference)
    assert ambiguous["stop_reason"] == "field_not_unique" and len(reads) == 3
    # Re-discover by separate clues after both roles became ambiguous. Reuse
    # the original private oracle rows, but check the new physical revision.
    with watch_sqlite(source, path) as local:
        guards = dict(constraints, **local.guard())
        current_reference = dict(
            reference,
            source_revision=guards["expected_source_revision"],
            data_environment="synthetic",
        )

        async def select(**options):
            return await discover(
                client,
                baseline,
                "synthetic",
                source_id,
                service_id,
                "sqlite",
                numeric_terms=["value_", "actual"],
                calendar_terms=["time_", "observed"],
                **options,
            )

        reviewed_clues = receipt(*await select())
        assert (
            reviewed_clues["stop_reason"] is None
            and reviewed_clues["field_bindings_sha256"]
            == reviewed["field_bindings_sha256"]
        )
        status, chosen = await select(
            preflight="sum",
            window=bounds,
            with_counts=True,
            schema_receipt=reviewed_clues,
        )
        assert status == "ok" and len(reads) == 3
        checked = receipt(status, chosen)
        assert checked["window_counts_requested"] and checked["query_executed"] is False
        assert checked["evidence_binding"]["schema_receipt_sha256"] == fingerprint(
            reviewed_clues
        )
        assert checked["evidence_binding"]["revision_sha256"] == fingerprint(
            current_reference["source_revision"]
        )
        request = chosen["prepared_request"]
        plan = chosen["prepared_plan"]
        assert (
            request["table"] == reference["table"]
            and request["expected_field_context_sha256"]
            == reviewed_clues["field_context_sha256"]
        )
        assert plan["outputs"] == ["metric", "records", "observed", "distinct_times"]
        assert plan["aggregate_review"]["count_status"] == "ready"
        response = await client.call(
            route[4],
            dict(request=request, expected_query_ref=plan["query_ref"], **guards),
            catalog,
        )
        packet = response["structuredContent"]
        assert packet["status"] == "ok" and len(reads) == 4
        assert packet["data"]["rows"] == [
            dict(metric=0, records=4, observed=3, distinct_times=3)
        ]
        await compare_offline(root, checked, packet, current_reference)
        assert len(reads) == 4
    for report in (
        reviewed,
        result,
        mismatch,
        stale,
        ambiguous,
        reviewed_clues,
        checked,
    ):
        assert (
            not report["production_verified"] and not report["business_data_verified"]
        )
        assert all(
            value not in json.dumps(report) for value in (table, numeric, stamp, token)
        )
    return dict(
        scope="isolated_synthetic_discovery_replay",
        model_called=False,
        required_guards_and_preflight=True,
        discovered_without_table_name=True,
        reviewed_schema_matched=True,
        same_source_recomputed=True,
        independent_source_verified=False,
        same_sum_substitution_stopped=True,
        stale_schema_stopped=True,
        ambiguous_field_stopped=True,
        counted_field_context_verified=True,
        offline_window_counts_matched=True,
        equal_sum_missing_null_stopped=True,
        coverage_verified=False,
        autonomous_planning_verified=False,
        native_query_calls=len(reads),
        overlapping_providers_verified=True,
        execution=audit.verify_file(root / "calls.jsonl"),
        production_verified=False,
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions for acceptance")
    print(
        json.dumps(
            asyncio.run(
                run(
                    shared_check=verify,
                    with_catalog=True,
                    require_read_constraints=True,
                    require_query_ref=True,
                    extra_query_tables=("main.probe_*",),
                )
            ),
            indent=2,
        )
    )
