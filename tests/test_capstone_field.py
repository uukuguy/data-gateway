"""Verify the distributable checker outside the gateway source tree."""

import asyncio
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from zipfile import ZipFile

import pytest

from scripts.build_capstone_field_check import build


def test_field_payload_is_reproducible_and_excludes_runtime_inputs(tmp_path):
    app = tmp_path / "check.pyz"
    digest = build(app)
    assert digest == build(tmp_path / "other.pyz")
    assert digest == hashlib.sha256(app.read_bytes()).hexdigest()
    assert app.with_suffix(".pyz.sha256").read_text() == f"{digest}  check.pyz\n"
    with ZipFile(app) as archive:
        assert {Path(n).name for n in archive.namelist()} == {
            "__init__.py",
            "__main__.py",
            "capability_summary.py",
            "evidence_revision.py",
            "declared_types.py",
            "capstone_compare.py",
            "capstone_task_compare.py",
            "capstone_task_display.py",
            "capstone_task_trace.py",
            "agent_environment.py",
            "agent_query.py",
            "capstone_field_errors.py",
            "capstone_field_terms.py",
            "capstone_metadata.py",
            "capstone_query_plan.py",
            "capstone_role_routes.py",
            "check_capstone_sources.py",
            "check_capstone_catalog.py",
            "check_capstone_pair.py",
            "check_capstone_schema.py",
        }
    missing = subprocess.run(
        [sys.executable, "-I", "-S", app, "doctor"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert missing.returncode and "Capstone Python environment" in missing.stderr


def test_field_cli_over_isolated_http(tmp_path):
    pytest.importorskip("capstone_agent.data_gateway_mcp")
    pytest.importorskip("epri_query.server")
    pytest.importorskip("epri_catalog.server")
    from scripts.check_capstone_native_grants import run

    app = tmp_path / "check.pyz"
    build(app)
    python = (
        Path(__file__).resolve().parents[2]
        / "capstone/packages/capstone-agent/.venv/bin/python"
    )
    if not python.is_file():
        pytest.skip("Requires a separate installed Capstone environment")

    async def cli(command, *args, code=0):
        proc = await asyncio.create_subprocess_exec(
            python,
            "-I",
            app,
            command,
            *args,
            cwd=tmp_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        assert proc.returncode == code, stderr.decode()[-400:] or json.loads(
            stdout
        ).get("stop_reason")
        if code and not stdout:
            assert b"unrecognized arguments" in stderr
            return
        return json.loads(stdout)

    async def check(root, token, client, path, gate, reads):
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE test_window(amount REAL, stamp TIMESTAMP(6))")
            db.execute(
                "CREATE TABLE SG_CON_PWRGRID_B(ID TEXT PRIMARY KEY, NAME TEXT REFERENCES SG_CON_PWRGRID_B(ID), "
                "PARENT_ID TEXT REFERENCES SG_CON_PWRGRID_B(ID))"
            )
            db.executescript("""
                CREATE TABLE ref_key (a TEXT,b TEXT,PRIMARY KEY(a,b));
                CREATE TABLE fk_source (x TEXT,y TEXT,FOREIGN KEY(x,y) REFERENCES ref_key(b,a));
                CREATE TABLE fk_dual (x TEXT,y TEXT,FOREIGN KEY(x,y) REFERENCES ref_key(a,b),
                    FOREIGN KEY(x,y) REFERENCES ref_key(b,a));
                CREATE TABLE SG_CON_PWRGRID_B_ARCHIVE(ID TEXT);
                CREATE TABLE SG_DEV_ACLINE_B(ID TEXT, NAME TEXT, START_ST_ID TEXT);
                CREATE TABLE SG_CON_PLANT_B(ID TEXT, NAME TEXT);
                CREATE TABLE SG_CON_SUBSTATION_B(ID TEXT, NAME TEXT REFERENCES SG_CON_PWRGRID_B(ID), PG_ID TEXT);
            """)
        assert not (await cli("doctor"))["gateway_contacted"]
        conn = ("--connection", client.connection_path, "--expect", "synthetic")
        baseline = tmp_path / "baseline.json"
        available = await cli("sources", *conn)
        assert len(available["descriptions"]) == 2
        assert all(
            row["require_read_constraints"] is True for row in available["descriptions"]
        )
        baseline.write_text(json.dumps(available))
        from capstone_agent.data_gateway_mcp import GatewayError
        from unittest.mock import patch

        catalog = await client.prepare()
        for name in (
            "epri-query__search_data_catalog",
            "epri-catalog__discover_business_objects",
        ):
            (key,) = [
                k for k, value in catalog["tools"].items() if value["name"] == name
            ]
            contract = (await client.exact_contracts([key], catalog))[key][
                "inputSchema"
            ]
            assert set(contract["required"]) == {
                "expected_data_environment",
                "expected_source_sha256",
                "expected_service_sha256",
            }
            with patch.object(client, "_progressive_call") as dispatch:
                with pytest.raises(GatewayError, match="gateway_arguments_invalid"):
                    await client.call(key, {}, catalog)
                dispatch.assert_not_called()
        common = (*conn, "--baseline", baseline, "--expect-driver", "sqlite")
        for purpose in ("metadata", "preflight", "full"):
            pair = await cli(
                "pair", *common, "--require-source-revision", "--purpose", purpose
            )
            assert pair["pair_found"] and pair["requested_purpose"] == purpose
            policy = pair["checked_policy"]
            assert policy["directory_requires_read_constraints"] is True
            assert policy["query_requires_read_constraints"] is True
            assert ("execution_requires_query_ref" in policy) == (purpose == "full")
            assert not reads
        grid_ref = "main.SG_CON_PWRGRID_B"
        from scripts.check_capstone_catalog import fingerprint

        paired = (*common, "--from-pair")
        ambiguous = await cli("schema", *paired, "--query", grid_ref, code=2)
        assert ambiguous["stop_reason"] == "table_not_unique"
        exact = await cli("schema", *paired, "--exact-table", grid_ref)
        assert exact["stop_reason"] is None and grid_ref not in json.dumps(exact)
        wrong_case = await cli(
            "schema", *paired, "--exact-table", grid_ref.lower(), code=2
        )
        assert wrong_case["stop_reason"] == "table_not_found"
        fk = (*common, "--from-pair", "--foreign-key-target", "main.ref_key", "--query")
        checked = await cli("schema", *fk, "fk_source")
        assert checked["scope"] == "authorized_foreign_key_preflight_only"
        assert checked["field_pairs"] == 2 and not checked["query_executed"]
        assert (
            not checked["cardinality_verified"]
            and not checked["business_semantics_verified"]
        )
        assert "ref_key" not in json.dumps(checked) and "fk_source" not in json.dumps(
            checked
        )
        assert (await cli("schema", *fk, "fk_dual", code=2))[
            "stop_reason"
        ] == "foreign_key_ambiguous"
        assert (await cli("schema", *fk, "test_window", code=2))[
            "stop_reason"
        ] == "foreign_key_unavailable"
        assert not reads
        directory = await cli("pair", *common, "--list-objects")
        choices = {item["object_type"]: item for item in directory["object_types"]}
        assert directory["scope"] == "authorized_directory_metadata_only"
        assert (
            not directory["query_schema_checked"]
            and not directory["relationship_verified"]
        )
        assert set(choices) == {"grid", "plant", "line", "substation"}
        assert directory["unavailable_type_counts"]["source_table_not_discovered"] > 0
        hidden = await cli("schema", *paired, "--object-type", "generator", code=2)
        assert (
            hidden["stop_reason"] == "source_table_not_discovered"
            and hidden["next_action"]
        )
        assert "SG_DEV_" not in json.dumps(hidden) and not reads
        assert choices["line"]["relations"] == {
            "start_station": "schema_ready",
            "end_station": "relation_field_missing",
        }
        assert "SG_CON_" not in json.dumps(directory)
        assert "START_ST_ID" not in json.dumps(directory)
        grid = next(
            item for item in directory["object_types"] if item["label"] == "电网"
        )
        (edge,) = [k for k, v in grid["relations"].items() if v == "schema_ready"]
        args = (
            *common,
            "--from-pair",
            "--query",
            "test_window",
            "--numeric-field",
            "amount",
            "--preflight",
            "avg",
        )
        result = await cli("schema", *args)
        assert result["stop_reason"] is None and result["query_executed"] is False
        assert result["evidence_binding"]["source_revision_bound"]
        assert "test_window" not in json.dumps(result)
        # A subject hint alone can locate typed fields. Recheck the same
        # selection against a reviewed receipt without reading a record.
        typed_args = (
            *paired,
            "--term",
            "window",
            "--unique-numeric-field",
            "--unique-time-field",
        )
        typed = await cli("schema", *typed_args)
        assert typed["inferred_field_positions"] == {"numeric": 0, "time": 1}
        assert typed["business_semantics_verified"] is False
        assert "amount" not in json.dumps(typed) and "stamp" not in json.dumps(typed)
        typed_path = tmp_path / "typed.json"
        typed_path.write_text(json.dumps(typed))
        planned = await cli(
            "schema",
            *typed_args,
            "--schema-receipt",
            typed_path,
            "--preflight",
            "avg",
            "--window",
            "2024-01-01",
            "2024-02-01",
        )
        assert planned["query_executed"] is False and not reads
        assert planned["evidence_binding"]["schema_receipt_sha256"] == fingerprint(
            typed
        )
        assert planned["field_bindings_sha256"] == typed["field_bindings_sha256"]
        # The authorized catalog has more than five tables. No table hint,
        # exact field name or explicit metadata keyword is supplied.
        search_fields = (*paired, "--numeric-field", "MOU", "--time-field", "tam")
        reviewed_schema = await cli("schema", *search_fields)
        schema_path = tmp_path / "schema.json"
        schema_path.write_text(json.dumps(reviewed_schema))
        guarded = (
            *search_fields,
            "--schema-receipt",
            schema_path,
            "--preflight",
            "avg",
            "--window",
            "2024-01-01",
            "2024-02-01",
        )
        inferred = await cli("schema", *guarded)
        assert inferred["evidence_binding"]["schema_receipt_sha256"] == fingerprint(
            reviewed_schema
        )
        assert inferred["stop_reason"] is None and inferred["query_executed"] is False
        assert inferred["match_sources"] == ["column_name", "column_name"]
        assert inferred["candidates_checked"] == 1
        assert inferred["table_sha256"] == result["table_sha256"]
        assert inferred["field_bindings_sha256"] == fingerprint(
            dict(numeric="amount", time="stamp")
        )
        assert all(
            name not in json.dumps(inferred)
            for name in ("test_window", "amount", "stamp")
        )
        assert not reads
        await cli("schema", *args, "--verify-synthetic", code=2)
        receipt = tmp_path / "directory.json"
        receipt.write_text(json.dumps(directory))
        selection = (
            *common,
            "--from-pair",
            "--directory-receipt",
            receipt,
            "--object-type",
            grid["object_type"],
            "--relation",
            edge,
        )
        reviewed = directory["evidence_binding"]
        pair_ids = (reviewed["directory_service_sha256"], reviewed["service_sha256"])
        pinned = await cli("pair", *common, "--pair-services", *pair_ids)
        assert pinned["selected_services"] == dict(
            directory=pair_ids[0], query=pair_ids[1]
        )
        wrong = await cli(
            "schema", *selection, "--pair-services", *reversed(pair_ids), code=2
        )
        assert wrong["stop_reason"] == "directory_receipt_mismatch"
        assert "evidence_binding" not in wrong
        selection = (*selection, "--pair-services", *pair_ids)
        mapped = await cli("schema", *selection)
        assert mapped["stop_reason"] is None, mapped
        binding = mapped["evidence_binding"]
        assert binding["directory_receipt_sha256"] == fingerprint(directory)
        assert binding["relationship_verified"] is False
        assert all(
            binding[key] == value
            for key, value in directory["evidence_binding"].items()
        )
        assert binding["source_revision_bound"] and "relation_sha256" in binding
        assert "PARENT_ID" not in json.dumps(mapped)
        assert "SG_CON_PWRGRID_B" not in json.dumps(mapped)
        assert binding["target_field_checked"] is True
        assert binding["target_types_checked"] == 1
        assert len(binding["target_schemas_sha256"]) == 64
        verified = await cli("schema", *selection, "--require-relation-fk")
        assert verified["stop_reason"] is None and not verified["query_executed"]
        assert verified["evidence_binding"]["directory_foreign_key_matched"] is True
        assert verified["evidence_binding"]["relationship_verified"] is False
        assert (
            verified["evidence_binding"]["target_schemas_sha256"]
            == binding["target_schemas_sha256"]
        )
        assert "PARENT_ID" not in json.dumps(verified) and "SG_CON_" not in json.dumps(
            verified
        )
        for kind, relation, reason in [
            ("line", "start_station", "relation_target_ambiguous"),
            ("substation", "grid", "relation_foreign_key_mismatch"),
        ]:
            rejected = await cli(
                "schema",
                *common,
                "--from-pair",
                "--object-type",
                kind,
                "--relation",
                relation,
                "--require-relation-fk",
                code=2,
            )
            assert rejected["stop_reason"] == reason
            assert "evidence_binding" not in rejected
        assert not reads
        # Both targets are mapped in the directory. Only one is authorized for query.
        refused = await cli(
            "schema",
            *common,
            "--from-pair",
            "--object-type",
            "line",
            "--relation",
            "start_station",
            code=2,
        )
        assert refused["stop_reason"] == "relation_target_unavailable", refused
        assert "evidence_binding" not in refused
        assert "SG_CON_PLANT_B" not in json.dumps(refused)
        station = await cli(
            "schema",
            *common,
            "--from-pair",
            "--object-type",
            "substation",
            "--relation",
            "grid",
        )
        assert station["stop_reason"] is None, station
        assert (
            station["evidence_binding"]["target_schemas_sha256"]
            == binding["target_schemas_sha256"]
        )
        from epri_query.database.backend import DatabaseBackend

        with closing(sqlite3.connect(path)) as db, db:
            db.execute("ALTER TABLE test_window ADD COLUMN changed TEXT")
        from epri_query.database.exploration import Exploration

        with patch.object(
            Exploration, "prepare", side_effect=AssertionError("stale schema")
        ) as prepare:
            stale_schema = await cli("schema", *guarded, code=2)
            assert stale_schema["stop_reason"] == "schema_receipt_mismatch"
            assert (
                "request_sha256" not in stale_schema
                and "evidence_binding" not in stale_schema
            )
            prepare.assert_not_called()
        with patch.object(
            DatabaseBackend,
            "list_tables",
            side_effect=AssertionError("stale selection"),
        ) as search:
            stale = await cli("schema", *selection, code=2)
            assert stale["stop_reason"] == "directory_receipt_mismatch"
            assert "evidence_binding" not in stale
            search.assert_not_called()
        fresh = await cli("pair", *common, "--list-objects")
        assert fresh["object_types"] == directory["object_types"]
        assert (
            fresh["directory_mapping_sha256"] == directory["directory_mapping_sha256"]
        )
        receipt.write_text(json.dumps(fresh))
        assert (await cli("schema", *selection))["stop_reason"] is None

        with closing(sqlite3.connect(path)) as db, db:
            db.execute("ALTER TABLE test_window ADD COLUMN amount_total REAL")
            db.execute("ALTER TABLE test_window ADD COLUMN stamp_end TIMESTAMP")
        ambiguous = await cli("schema", *args, code=2)
        assert ambiguous["stop_reason"] == "field_not_unique"
        assert "request_sha256" not in ambiguous
        bounds = ["2024-01-01", "2024-02-01"]
        plan = await cli(
            "schema",
            *paired,
            "--exact-table",
            "main.test_window",
            "--exact-numeric-field",
            "amount",
            "--exact-time-field",
            "stamp",
            "--preflight",
            "avg",
            "--window",
            *bounds,
        )
        assert plan["stop_reason"] is None and not plan["query_executed"]
        assert plan["exact_field_types"] == ["numeric", "time"]
        assert plan["field_bindings_sha256"] == fingerprint(
            dict(numeric="amount", time="stamp")
        )
        assert plan["request_sha256"] == fingerprint(
            dict(
                table="main.test_window",
                limit=1,
                aggregates=[{"op": "avg", "field": "t.amount", "as": "metric"}],
                filters=[dict(field="t.stamp", op="range", value=bounds)],
            )
        )
        assert all(
            name not in json.dumps(plan) for name in ("amount", "stamp", "test_window")
        )
        assert not reads

        role_args = (
            *paired,
            "--numeric-term",
            "amount",
            "--numeric-term",
            "total",
            "--calendar-term",
            "stamp",
            "--calendar-term",
            "end",
        )
        clues = await cli("schema", *role_args)
        assert clues["field_match_sources"] == {
            "numeric": ["column_name"] * 2,
            "time": ["column_name"] * 2,
        }
        assert clues["field_bindings_sha256"] == fingerprint(
            dict(numeric="amount_total", time="stamp_end")
        )
        assert "total" not in json.dumps(clues) and "stamp_end" not in json.dumps(clues)
        clue_path = tmp_path / "clue.json"
        clue_path.write_text(json.dumps(clues))
        args_for_plan = (
            "--schema-receipt",
            clue_path,
            "--preflight",
            "avg",
            "--window",
            "2024-01-01",
            "2024-02-01",
        )
        counted = await cli("schema", *role_args, *args_for_plan, "--with-counts")
        assert counted["window_counts_requested"] is True
        assert counted["query_executed"] is False and not reads
        planned = await cli("schema", *role_args, *args_for_plan)
        assert counted["request_sha256"] != planned["request_sha256"]
        assert counted["plan_sha256"] != planned["plan_sha256"]
        assert planned["field_context_sha256"] == clues["field_context_sha256"]
        assert planned["query_executed"] is False and not reads
        changed = await cli(
            "schema",
            *(("tota" if v == "total" else v) for v in role_args),
            *args_for_plan,
            code=2,
        )
        assert changed["stop_reason"] == "schema_receipt_mismatch" and not reads
        # Revoke the isolated reader after successful discovery. No stale evidence
        # or raw gateway diagnostics should be returned on any of the three paths.
        from scripts.check_capstone_native_grants import write_grants

        write_grants(root, {})
        for command, arguments in (
            ("sources", conn),
            ("pair", common),
            ("schema", selection),
        ):
            stopped = await cli(command, *arguments, code=2)
            assert stopped["scope"] == "field_check_stopped", stopped
            assert stopped["command"] == command
            assert stopped["stop_reason"] == "gateway_authentication_failed"
            assert not stopped["automatic_retry_allowed"]
            assert not {
                "descriptions",
                "object_types",
                "evidence_binding",
            }.intersection(stopped)
            assert token not in json.dumps(stopped)
        assert not reads

    asyncio.run(
        run(
            shared_check=check,
            with_catalog=True,
            require_read_constraints=True,
            extra_query_tables=(
                "main.SG_CON_PWRGRID_B_ARCHIVE",
                "main.test_window",
                "main.ref_key",
                "main.fk_source",
                "main.fk_dual",
                "main.SG_DEV_ACLINE_B",
                "main.SG_CON_SUBSTATION_B",
            ),
            extra_catalog_tables=(
                "main.SG_DEV_ACLINE_B",
                "main.SG_CON_SUBSTATION_B",
                "main.SG_CON_PLANT_B",
            ),
        )
    )


def test_metadata_only_pair_without_structured_query_publication():
    pytest.importorskip("capstone_agent.data_gateway_mcp")
    pytest.importorskip("epri_query.server")
    pytest.importorskip("epri_catalog.server")
    from scripts.check_capstone_native_grants import run
    from scripts.check_capstone_sources import check_sources
    from scripts.check_capstone_pair import check
    from scripts.check_capstone_schema import discover

    async def verify(root, token, client, path, gate, reads):
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "CREATE TABLE SG_CON_PWRGRID_B(ID TEXT, NAME TEXT, PARENT_ID TEXT)"
            )
        baseline = await check_sources(client, "synthetic")
        full = await check(client, baseline, "synthetic")
        assert full["stop_reason"] == "no_unique_pair" and not full["pair_found"]
        assert full["role_pair_counts"] == dict(metadata=1, preflight=0, full=0)
        assert full["requested_purpose"] == "full" and "checked_policy" not in full
        limited = await check(client, baseline, "synthetic", purpose="preflight")
        assert not limited["pair_found"] and limited["requested_purpose"] == "preflight"
        metadata = await check(client, baseline, "synthetic", purpose="metadata")
        assert metadata["pair_found"] and "object_types" not in metadata
        directory = await check(
            client, baseline, "synthetic", list_objects=True, expected_driver="sqlite"
        )
        assert directory["scope"] == "authorized_directory_metadata_only"
        (kind,) = directory["object_types"]
        args = dict(
            from_pair=True, object_type=kind["object_type"], directory_receipt=directory
        )
        status, schema = await discover(
            client, baseline, "synthetic", None, None, "sqlite", **args
        )
        assert status == "ok" and schema["evidence_binding"]["source_revision_bound"]
        assert "prepared_plan" not in schema
        status, plan = await discover(
            client,
            baseline,
            "synthetic",
            None,
            None,
            "sqlite",
            preflight="sum",
            numeric_field="amount",
            **args,
        )
        assert (status, plan) == ("no_unique_pair", None)
        assert not reads
        return {}

    asyncio.run(run(shared_check=verify, with_catalog=True, metadata_only=True))


@pytest.mark.parametrize(
    "raw",
    [
        '{"key": 1, "key": 2}',
        '{"keys":{"a":0,"a":1}}',
        "[]",
        '{"key":NaN}',
        '{"key":Infinity}',
        '{"key":1e999}',
        "not-json",
    ],
)
def test_reject_ambiguous_receipt_files(tmp_path, raw):
    from scripts.capstone_field_errors import InvalidReceipt, read_receipt

    path = tmp_path / "receipt.json"
    path.write_text(raw)
    with pytest.raises(InvalidReceipt):
        read_receipt(path)


def test_stopped_receipt_exposes_only_reviewed_codes():
    adapter = pytest.importorskip("capstone_agent.data_gateway_mcp")
    from scripts.capstone_field_errors import failure_receipt
    from scripts.check_capstone_sources import identity

    for error, expected in (
        (
            adapter.GatewayError("gateway_timeout", result_unknown=True),
            "gateway_timeout",
        ),
        (
            adapter.GatewayError("gateway_publication_changed"),
            "gateway_publication_changed",
        ),
        (adapter.GatewayError("private-message"), "field_check_failed"),
        (ValueError("gateway_timeout"), "field_check_failed"),
    ):
        stopped = failure_receipt("sources", error)
        assert stopped["stop_reason"] == expected
        assert stopped.get("result_unknown", False) == (expected == "gateway_timeout")
        assert not stopped["automatic_retry_allowed"]
        assert "private" not in json.dumps(stopped)
    with pytest.raises(ValueError) as caught:
        identity({"isError": True, "content": "private-message"})
    stopped = failure_receipt("pair", caught.value)
    assert stopped["stop_reason"] == "source_description_unavailable"
    assert "private" not in json.dumps(stopped)


def test_gateway_rejects_missing_read_constraints_before_native_dispatch():
    """A client without local validation still cannot start a native read."""
    pytest.importorskip("capstone_agent.data_gateway_mcp")
    pytest.importorskip("epri_query.server")
    pytest.importorskip("epri_catalog.server")
    from unittest.mock import patch
    from scripts.check_capstone_native_grants import run

    async def verify(root, token, client, path, gate, reads):
        catalog = await client.prepare()
        keys = [
            key
            for key, tool in catalog["tools"].items()
            if tool["name"]
            in {
                "epri-query__search_data_catalog",
                "epri-catalog__discover_business_objects",
            }
        ]
        assert len(keys) == 2
        contracts = await client.exact_contracts(keys, catalog)
        async with client.connect() as connection:
            with patch("data_gateway.toolset_runtime.invoke") as dispatch:
                for key in keys:
                    result = await client._progressive_call(
                        connection, catalog, contracts[key], {}, {}
                    )
                    assert result.isError
                    assert "expected_" in result.content[0].text
                dispatch.assert_not_called()
        assert not reads
        return {}

    asyncio.run(
        run(shared_check=verify, with_catalog=True, require_read_constraints=True)
    )
