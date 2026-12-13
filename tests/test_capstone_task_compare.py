"""Exercise the sealed field checker against a completed, isolated task directory."""

import asyncio
from copy import deepcopy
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
    fmt = "html" if counted else "markdown"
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

    previous = dict(ref, window=["2024-12-31", "2025-01-01"], rows=[["2024-12-31", 3]])

    async def verify(root, token, client, path, gate, reads):
        monkeypatch.setenv("DATA_GATEWAY_TOKEN", token)
        gate.release.set()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE probe(stamp TIMESTAMP, amount INTEGER)")
            db.executemany("INSERT INTO probe VALUES (?,?)", rows + previous["rows"])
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
        other = deepcopy(args)
        other["request"]["filters"][0]["value"] = previous["window"]
        change = dict(
            operation="percent_change",
            inputs=[
                dict(evidence_id=key, pointer="/data/rows/0/answer")
                for key in ["e0003", "e0005"]
            ],
        )
        scale = dict(
            operation="scale",
            factor=0.01,
            inputs=[dict(evidence_id="e0006", pointer="/value")],
        )
        steps = [
            (PROVIDER + "__describe_service", {}),
            (PREPARE, args),
            (EXECUTE, args),
            (PREPARE, other),
            (EXECUTE, other),
            ("calculate", change),
            ("calculate", scale),
            (
                "submit_report",
                dict(
                    title="核验",
                    summary="汇总 {{value}}，变化 {{derived}}",
                    sections=[
                        dict(heading="结论", body="汇总 {{value}}"),
                        dict(heading="依据与局限", body="合成"),
                    ],
                    citations=["e0003"],
                    metrics=[
                        dict(
                            id="value",
                            label="汇总 & 统计",
                            unit="MWh",
                            decimals=3,
                            ref=dict(
                                evidence_id="e0003", pointer="/data/rows/0/answer"
                            ),
                        ),
                        dict(
                            id="derived",
                            label="变化",
                            ref=dict(evidence_id="e0007", pointer="/value"),
                        ),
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
                        ),
                    ],
                ), {}

        with watch_sqlite("synthetic", path) as snapshot:
            ref["source_revision"] = snapshot.guard()["expected_source_revision"]
            previous["source_revision"] = ref["source_revision"]
            state = await run_task(
                "核验",
                resolve_requirements(
                    {
                        "delivery": {"format": fmt},
                        "data": {
                            "allow_synthetic": True,
                            "expected_data_environment": "synthetic",
                        },
                    }
                ),
                None,
                output,
                model=Stub(),
                mcp_url=json.loads(client.connection_path.read_text())["url"],
                max_turns=len(steps),
            )
        assert state["status"] == "complete", state.get("error")
        assert len(reads) == 2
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

    def check(
        reason=None,
        baseline=ref,
        metric="value",
        display=None,
        *,
        strict=False,
        legacy=False,
    ):
        options = ["--require-trace"] if strict else []
        if display is not None:
            spec = tmp_path / "approved.json"
            spec.write_text(json.dumps(display))
            options.extend(["--display-reference", spec])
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
                metric,
                *options,
            ],
            capture_output=True,
            text=True,
            cwd=tmp_path,
        )
        assert not proc.stderr, proc.stderr
        assert proc.returncode == (2 if reason else 0), proc.stdout
        report = json.loads(proc.stdout)
        assert report["stop_reason"] == reason
        matched = reason is None or display is not None
        assert report["task_metric_matched"] is matched
        assert report["publication_trace_matched"] is (matched and not legacy)
        assert report["window_counts_matched"] is (counted and matched)
        assert report["display_checked"] is (display is not None)
        assert report["display_matched"] is (display is not None and reason is None)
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

    check(strict=True)
    if counted:
        trace = output / "mcp-trace.jsonl"
        original_trace = trace.read_bytes()
        events = [json.loads(line) for line in original_trace.splitlines()]
        trace.unlink()
        check("invalid_task_trace")
        for field, value in [
            (["session_id"], "another-session"),
            (["sequence"], 0),
            (
                [
                    "params",
                    "meta",
                    "data-gateway/progressive-discovery",
                    "access_view_id",
                ],
                "a" * 64,
            ),
            (
                [
                    "params",
                    "meta",
                    "data-gateway/progressive-discovery",
                    "expected_tool_contract_revision",
                ],
                "a" * 64,
            ),
            (
                [
                    "params",
                    "meta",
                    "data-gateway/progressive-discovery",
                    "expected_publication_revision",
                ],
                "a" * 64,
            ),
            (["params", "arguments", "expected_query_ref"], "b" * 64),
            (["result", "structuredContent", "data", "rows", 0, "answer"], True),
        ]:
            changed = deepcopy(events)
            item = next(e for e in changed if e["params"].get("name") == EXECUTE)
            for key in field[:-1]:
                item = item[key]
            item[field[-1]] = value
            trace.write_text("".join(json.dumps(e) + "\n" for e in changed))
            check("invalid_task_trace")
        trace.write_bytes(b"".join(original_trace.splitlines(keepends=True)[:-1]))
        check("invalid_task_trace")
        trace.write_bytes(original_trace)
        saved = {
            output / name: (output / name).read_bytes()
            for name in ("run.json", "discovery.json", "evidence.json")
        }
        for file, raw in saved.items():
            payload = json.loads(raw)
            if file.name == "run.json":
                for key in (
                    "publication_revision",
                    "access_view_id",
                    "mcp_session_id",
                    "mcp_trace_length",
                ):
                    del payload[key]
            elif file.name == "discovery.json":
                del payload["tool_contract_revisions"]
            else:
                for item in payload.values():
                    item.pop("mcp_sequence", None)
            file.write_text(json.dumps(payload))
        check(legacy=True)
        check("invalid_task_trace", strict=True)
        for file, raw in saved.items():
            file.write_bytes(raw)
    change_ref = dict(operation="percent_change", inputs=[ref, previous])
    scaled = dict(operation="scale", factor=0.01, inputs=[change_ref])
    check(None, scaled, "derived")
    spec = dict(id="value", label="汇总 & 统计", unit="MWh", decimals=3)
    check(display=spec)
    check(
        None, scaled, "derived", dict(id="derived", label="变化", unit="", decimals=2)
    )
    check("display_definition_mismatch", display=dict(spec, unit="kWh"))
    check("display_definition_mismatch", display=dict(spec, decimals=2))
    check("invalid_display_reference", display=dict(spec, decimals=True))
    report = output / ("report.html" if fmt == "html" else "report.md")
    rendered = report.read_text()
    assert "1.000 MWh" in rendered
    report.write_text(rendered.replace("1.000 MWh", "1.001 MWh", 1))
    check("display_artifact_mismatch", display=spec)
    if fmt == "html":
        report.write_text(
            rendered.replace('class="number">1.000', 'class="number">1.002')
        )
        check("display_artifact_mismatch", display=spec)
    else:
        path = output / "document.json"
        original = path.read_bytes()
        doc = json.loads(original)
        doc["summary"] = "无占位"
        doc["sections"][0]["body"] = "仅正文"
        path.write_text(json.dumps(doc))
        check("metric_not_displayed", display=spec)
        path.write_bytes(original)
    report.write_text(rendered)
    check("calculation_context_mismatch", dict(scaled, factor=0.1), "derived")
    reversed_order = dict(change_ref, inputs=[previous, ref])
    check("metric_context_mismatch", dict(scaled, inputs=[reversed_order]), "derived")
    altered = dict(change_ref, inputs=[ref, dict(previous, rows=[["2024-12-31", 4]])])
    check("aggregate_mismatch", dict(scaled, inputs=[altered]), "derived")
    missing = dict(change_ref, inputs=[dict(ref, rows=rows[:1]), previous])
    check(
        "record_count_mismatch" if counted else None,
        dict(scaled, inputs=[missing]),
        "derived",
    )
    path = output / "evidence.json"
    original = path.read_bytes()
    for key, field, value, reason in [
        ("e0006", "value", 0, "calculation_mismatch"),
        ("e0007", "value", 0, "calculation_mismatch"),
        ("e0006", "status", "partial", "calculation_context_mismatch"),
        ("e0006", "operation", "difference", "calculation_context_mismatch"),
    ]:
        obj = json.loads(original)
        obj[key]["result"][field] = value
        path.write_text(json.dumps(obj))
        check(reason, scaled, "derived")
    obj = json.loads(original)
    for field in ("arguments", "result"):
        obj["e0006"][field]["inputs"][0]["evidence_id"] = "e0007"
    path.write_text(json.dumps(obj))
    check("invalid_task_evidence", scaled, "derived")
    path.write_bytes(original)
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


@pytest.mark.parametrize(
    ("operation", "inputs", "factor", "expected"),
    [
        ("sum", [1e16, 1, -1e16], None, 1),
        ("mean", [3, 4], None, 3.5),
        ("min", [4, 2, 8], None, 2),
        ("max", [4, 2, 8], None, 8),
        ("scale", [4], 0.5, 2),
        ("difference", [1, 4], None, -3),
        ("ratio", [1, 4], None, 0.25),
        ("percent_change", [1, 4], None, -75),
    ],
)
def test_offline_arithmetic_agrees_with_task_client(
    operation, inputs, factor, expected
):
    from decimal import Decimal
    from data_gateway.agent_documents import EvidenceStore
    from scripts.capstone_task_compare import calculate

    store = EvidenceStore()
    links = [
        dict(
            evidence_id=store.add("read", {}, dict(status="ok", value=v)),
            pointer="/value",
        )
        for v in inputs
    ]
    args = dict(operation=operation, inputs=links)
    if factor is not None:
        args["factor"] = factor
        factor = Decimal(str(factor))
    assert (
        calculate(operation, inputs, factor)
        == store.calculate(args)["value"]
        == expected
    )


@pytest.mark.parametrize(
    ("op", "values"),
    [
        ("ratio", [1, 0]),
        ("percent_change", [1, 0]),
        ("scale", [1, 2]),
        ("difference", [1]),
        ("min", []),
        ("unsupported", [1, 2]),
    ],
)
def test_offline_arithmetic_rejects_undefined_inputs(op, values):
    from scripts.capstone_task_compare import calculate

    with pytest.raises((ValueError, ZeroDivisionError)):
        calculate(op, values, None)
