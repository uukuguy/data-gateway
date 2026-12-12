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
            "declared_types.py",
            "capstone_metadata.py",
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
        assert proc.returncode == code, stderr.decode()[-400:]
        if code:
            assert b"unrecognized arguments" in stderr
            return
        return json.loads(stdout)

    async def check(root, token, client, path, gate, reads):
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE test_window(amount REAL, stamp TIMESTAMP(6))")
            db.execute(
                "CREATE TABLE SG_CON_PWRGRID_B(ID TEXT, NAME TEXT, PARENT_ID TEXT)"
            )
        assert not (await cli("doctor"))["gateway_contacted"]
        conn = ("--connection", client.connection_path, "--expect", "synthetic")
        baseline = tmp_path / "baseline.json"
        baseline.write_text(json.dumps(await cli("sources", *conn)))
        common = (*conn, "--baseline", baseline, "--expect-driver", "sqlite")
        assert (await cli("pair", *common, "--require-source-revision"))["pair_found"]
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
        await cli("schema", *args, "--verify-synthetic", code=2)
        mapped = await cli(
            "schema",
            *common,
            "--from-pair",
            "--object-type",
            "grid",
            "--relation",
            "parent_grid",
        )
        assert mapped["stop_reason"] is None, mapped
        binding = mapped["evidence_binding"]
        assert binding["relationship_verified"] is False
        assert binding["source_revision_bound"] and "relation_sha256" in binding
        assert "PARENT_ID" not in json.dumps(mapped)
        assert "SG_CON_PWRGRID_B" not in json.dumps(mapped)
        assert not reads

    asyncio.run(
        run(
            shared_check=check,
            with_catalog=True,
            extra_query_tables=("main.test_window",),
        )
    )
