"""Exercise the sealed field checker against a completed, isolated task directory."""

import asyncio
from contextlib import closing
import json
import sqlite3
import subprocess
import sys

import pytest

from data_gateway.agent_runner import run_task
from data_gateway.task_requirements import resolve_requirements
from scripts.build_capstone_field_check import build
from scripts.check_capstone_catalog import fingerprint


@pytest.mark.parametrize("counted", [True, False])
def test_offline_task_metric_rechecks_original_task_and_private_reference(
    tmp_path, monkeypatch, counted
):
    pytest.importorskip("capstone_agent.data_gateway_mcp")
    pytest.importorskip("epri_query.server")
    pytest.importorskip("epri_catalog.server")
    from scripts.capstone_sqlite_evidence import watch_sqlite
    from scripts.check_capstone_native_grants import run, PROVIDER, PREPARE, EXECUTE

    output = tmp_path / "task"
    window = ["2025-01-01", "2025-01-02"]
    rows = [[window[0], 1], [window[0], None]]
    ref = dict(
        source_sha256=fingerprint("synthetic"),
        service_sha256=fingerprint("fixture-query"),
        data_environment="synthetic",
        table="main.probe",
        numeric_field="amount",
        time_field="stamp",
        window=window,
        op="sum",
        rows=rows,
    )

    async def verify(root, token, client, path, gate, reads):
        monkeypatch.setenv("DATA_GATEWAY_TOKEN", token)
        gate.release.set()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE probe(stamp TIMESTAMP, amount INTEGER)")
            db.executemany("INSERT INTO probe VALUES (?,?)", rows)
        args = dict(
            request=dict(
                table=ref["table"],
                limit=2,
                filters=[dict(field="t.stamp", op="range", value=window)],
                aggregates=[
                    {"op": op, "field": field, "as": alias}
                    for op, field, alias in [
                        ("count", "*", "totalRows"),
                        ("sum", "t.amount", "answer"),
                        ("count_distinct", "t.stamp", "times"),
                        ("count", "t.amount", "filled"),
                    ]
                ],
            )
        )
        if not counted:
            args["request"].pop("limit")
            args["request"]["aggregates"] = args["request"]["aggregates"][1:2]
        steps = [
            (PROVIDER + "__describe_service", {}),
            (PREPARE, args),
            (EXECUTE, args),
            (
                "submit_report",
                dict(
                    title="核验",
                    summary="{{value}}",
                    sections=[
                        dict(heading="结论", body="汇总"),
                        dict(heading="依据与局限", body="合成"),
                    ],
                    citations=["e0003"],
                    metrics=[
                        dict(
                            id="value",
                            label="汇总",
                            ref=dict(
                                evidence_id="e0003", pointer="/data/rows/0/answer"
                            ),
                        )
                    ],
                ),
            ),
        ]

        class Stub:
            model = kind = "fixed"
            n = 0

            async def complete(self, messages, tools):
                name, arg = steps[self.n]
                self.n += 1
                return dict(
                    role="assistant",
                    tool_calls=[
                        dict(
                            id=str(self.n),
                            type="function",
                            function=dict(name=name, arguments=json.dumps(arg)),
                        )
                    ],
                ), {}

        with watch_sqlite("synthetic", path) as snapshot:
            ref["source_revision"] = snapshot.guard()["expected_source_revision"]
            state = await run_task(
                "核验",
                resolve_requirements(
                    {
                        "data": {
                            "allow_synthetic": True,
                            "expected_data_environment": "synthetic",
                        }
                    }
                ),
                None,
                output,
                model=Stub(),
                mcp_url=json.loads(client.connection_path.read_text())["url"],
                max_turns=4,
            )
        assert state["status"] == "complete", state.get("error")
        assert len(reads) == 1
        return {}

    asyncio.run(
        run(
            shared_check=verify,
            with_catalog=True,
            require_read_constraints=True,
            require_query_ref=True,
            extra_query_tables=("main.probe",),
        )
    )
    # Both HTTP services and the database have been removed before the first comparison.
    app = tmp_path / "check.pyz"
    build(app)
    reference = tmp_path / "reference.json"

    def check(reason=None, baseline=ref):
        reference.write_text(json.dumps(baseline))
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                app,
                "compare-task",
                "--task-dir",
                output,
                "--reference",
                reference,
                "--metric-id",
                "value",
            ],
            capture_output=True,
            text=True,
            cwd=tmp_path,
        )
        assert not proc.stderr, proc.stderr
        assert proc.returncode == (2 if reason else 0), proc.stdout
        report = json.loads(proc.stdout)
        assert report["stop_reason"] == reason
        assert report["task_metric_matched"] is (reason is None)
        assert report["window_counts_matched"] is (counted and reason is None)
        assert not any(
            report[k]
            for k in (
                "gateway_contacted",
                "query_executed_by_checker",
                "business_answer_verified",
                "production_verified",
                "coverage_verified",
                "independent_source_verified",
            )
        )
        assert "probe" not in proc.stdout and "fixture-query" not in proc.stdout

    check()
    check("record_count_mismatch" if counted else None, dict(ref, rows=rows[:1]))
    check("aggregate_mismatch", dict(ref, rows=[[window[0], 2], rows[1]]))
    check("task_binding_mismatch", dict(ref, service_sha256="a" * 64))
    check("metric_context_mismatch", dict(ref, op="max"))
    for filename, keys, value, reason in [
        ("run.json", ["evidence_usable"], False, "invalid_task_evidence"),
        ("run.json", ["status"], "failed", "invalid_task_evidence"),
        (
            "document.json",
            ["metrics", 0, "ref", "pointer"],
            "/data/rows/0/totalRows",
            "metric_context_mismatch",
        ),
        (
            "evidence.json",
            ["e0003", "arguments", "expected_query_ref"],
            "b" * 64,
            "task_binding_mismatch",
        ),
        (
            "evidence.json",
            ["e0003", "source_description_id"],
            "e0002",
            "invalid_task_evidence",
        ),
        (
            "evidence.json",
            ["e0003", "result", "data", "truncated"],
            True,
            "invalid_task_evidence",
        ),
        (
            "evidence.json",
            ["e0002", "result", "data", "query_executed"],
            True,
            "invalid_task_evidence",
        ),
    ]:
        path = output / filename
        original = path.read_bytes()
        obj = json.loads(original)
        node = obj
        for key in keys[:-1]:
            node = node[key]
        node[keys[-1]] = value
        path.write_text(json.dumps(obj))
        check(reason)
        path.write_bytes(original)
