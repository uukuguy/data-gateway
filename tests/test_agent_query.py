import asyncio
from contextlib import closing
import sqlite3
import json

import pytest

from data_gateway.agent_query import TaskQueries, request_digest, verify_result_extent
from data_gateway.agent_runner import run_task
from data_gateway.task_requirements import resolve_requirements


def tool(name, role):
    fields = {"request": {}}
    if role == "query-execution/1":
        fields["expected_query_ref"] = {}
    return dict(
        name=name,
        meta={"data-gateway/operation-role": role},
        inputSchema={"properties": fields},
    )


def policy():
    tools = [
        tool(prefix + name, role)
        for prefix in ("a", "b")
        for name, role in (
            ("Review", "query-preflight/1"),
            ("Fetch", "query-execution/1"),
        )
    ]
    return TaskQueries(tools, {t["name"]: t["name"][0] for t in tools})


def preflight(queries, args, **overrides):
    queries.prepare("aReview", args, 1)
    data = dict(
        request_sha256=request_digest(args),
        query_ref="a" * 64,
        query_executed=False,
        execution_allowed=True,
        execution_plan=dict(data_query_executed=False),
    )
    queries.verify("aReview", args, dict(status="ok", data={**data, **overrides}), 1)


def test_plan_requires_same_service_and_request_and_a_later_turn():
    queries = policy()
    first = dict(request=dict(table="test", filters=[dict(value=1)]))
    other = dict(request=dict(table="test", filters=[dict(value=True)]))
    preflight(queries, first)
    for name, args, turn in [
        ("bFetch", first, 2),
        ("aFetch", first, 1),
        ("aFetch", other, 2),
        ("aFetch", dict(first, expected_query_ref="b" * 64), 2),
    ]:
        with pytest.raises(ValueError):
            queries.prepare(name, args, turn)
    preflight(queries, other)
    for args in (first, other):
        assert queries.prepare("aFetch", args, 2)["expected_query_ref"] == "a" * 64
        with pytest.raises(ValueError, match="aReview"):
            queries.prepare("aFetch", args, 3)


def test_rereview_or_denial_clears_previous_plan():
    queries = policy()
    args = dict(request=dict(table="test"))
    preflight(queries, args)
    preflight(queries, args, execution_allowed=False)
    with pytest.raises(ValueError):
        queries.prepare("aFetch", args, 2)
    preflight(queries, args)
    queries.forget("a")
    with pytest.raises(ValueError):
        queries.prepare("aFetch", args, 2)


@pytest.mark.parametrize(
    "corrupt",
    [
        dict(query_ref="bad"),
        dict(request_sha256="f" * 64),
        dict(query_executed=True),
        dict(execution_allowed=1),
        dict(execution_plan={}),
    ],
)
def test_untrusted_plan_is_not_usable(corrupt):
    queries = policy()
    args = dict(request=dict(table="test"))
    with pytest.raises(ValueError):
        preflight(queries, args, **corrupt)
    with pytest.raises(ValueError):
        queries.prepare("aFetch", args, 2)


def test_execution_requires_matching_reference_and_dameng_schema_recheck():
    queries = policy()
    args = dict(request=dict(table="test"))
    preflight(queries, args)
    bound = queries.prepare("aFetch", args, 2)
    data = dict(
        query_executed=True,
        execution_allowed=True,
        request_sha256=request_digest(args),
        query_ref="a" * 64,
        schema_rechecked=True,
        limit=100,
        returned_rows=0,
        rows=[],
        truncated=False,
        whole_result_returned=True,
    )
    for patch in (
        dict(query_ref="b" * 64),
        dict(schema_rechecked=False),
        dict(query_executed=False),
        dict(request_sha256="b" * 64),
    ):
        with pytest.raises(ValueError):
            queries.verify(
                "aFetch",
                bound,
                dict(
                    status="ok",
                    provenance=dict(driver="dameng"),
                    data={**data, **patch},
                ),
                2,
            )
    queries.verify(
        "aFetch",
        bound,
        dict(status="ok", provenance=dict(driver="dameng"), data=data),
        2,
    )


@pytest.mark.parametrize("truncated", [False, True])
def test_runner_uses_real_guarded_http_and_rejects_unreviewed_execution(
    monkeypatch, truncated
):
    pytest.importorskip("capstone_agent.data_gateway_mcp")
    pytest.importorskip("epri_query.server")
    pytest.importorskip("epri_catalog.server")
    from scripts.check_capstone_native_grants import run, PREPARE, EXECUTE, PROVIDER

    async def verify(root, token, client, path, gate, reads):
        monkeypatch.setenv("DATA_GATEWAY_TOKEN", token)
        gate.release.set()
        if truncated:
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("INSERT INTO stations VALUES ('s2')")
        args = dict(request=dict(table="main.stations", columns=["t.ID"], limit=1))
        changed = dict(request=dict(args["request"], limit=2))
        steps = [
            [(PROVIDER + "__describe_service", {})],
            [(EXECUTE, args), (PREPARE, args), (EXECUTE, args)],
            [(EXECUTE, changed), (EXECUTE, args), (EXECUTE, args)],
            [("inspect_result", dict(evidence_id="e0003", pointer="/data/rows"))],
            [
                (
                    "submit_report",
                    dict(
                        title="预检核验",
                        summary="已核对执行结果",
                        sections=[
                            dict(heading="结论", body="查询已执行"),
                            dict(heading="依据与局限", body="仅合成验证"),
                        ],
                        citations=["e0003"],
                    ),
                )
            ],
        ]

        class Stub:
            model = kind = "fixed"
            index = 0

            async def complete(self, messages, definitions):
                functions = {t["function"]["name"]: t["function"] for t in definitions}
                description = functions[EXECUTE]["description"]
                hints = json.loads(description.split("服务声明（选用参考）")[-1])
                assert hints["source_description"] == PROVIDER + "__describe_service"
                assert PREPARE in hints["companion_tools"]
                assert hints["applicable_questions"]
                assert "discover_measurement_services" not in messages[0]["content"]
                schema = next(
                    t["function"]["parameters"]
                    for t in definitions
                    if t["function"]["name"] == EXECUTE
                )
                assert "expected_query_ref" not in schema["properties"]
                calls = steps[self.index]
                self.index += 1
                return dict(
                    role="assistant",
                    tool_calls=[
                        dict(
                            id=str(i),
                            type="function",
                            function=dict(name=name, arguments=json.dumps(arg)),
                        )
                        for i, (name, arg) in enumerate(calls)
                    ],
                ), {}

        output = root / "task"
        req = resolve_requirements(
            {
                "data": {
                    "allow_synthetic": True,
                    "expected_data_environment": "synthetic",
                }
            }
        )
        state = await run_task(
            "验证预检",
            req,
            None,
            output,
            model=Stub(),
            mcp_url=json.loads(client.connection_path.read_text())["url"],
            max_turns=5,
        )
        assert state["status"] == "complete", state.get("error")
        assert state["delivery"]["citations"] == ["e0001", "e0002", "e0003"]
        assert state["delivery"]["source_groups"] == [
            dict(
                group=1,
                descriptions=["e0001"],
                calls=["e0002", "e0003"],
                service_count=1,
            )
        ]
        assert state["delivery"]["has_gaps"] is truncated
        assert ("查询已截断" in (output / "report.html").read_text()) is truncated
        events = [
            json.loads(line)
            for line in (output / "events.jsonl").read_text().splitlines()
        ]
        assert [
            i for i, event in enumerate(events) if event["reply"].get("repairable")
        ] == [1, 3, 4, 6]
        for i in (5, 7):
            assert events[i]["reply"].get("query_truncated", False) is truncated
        if truncated:
            assert events[7]["reply"]["result_status"] == "partial"
        evidence = json.loads((output / "evidence.json").read_text())
        assert len(reads) == 1
        plan = evidence["e0002"]["result"]["data"]
        execution = evidence["e0003"]
        assert execution["source_description_id"] == "e0001"
        assert evidence["e0002"]["source_description_id"] == "e0001"
        assert execution["preflight_evidence_id"] == "e0002"
        assert execution["arguments"]["expected_query_ref"] == plan["query_ref"]
        assert (
            execution["arguments"]["expected_source_revision"]
            == plan["source_revision"]
        )
        assert execution["result"]["data"]["query_executed"] is True
        return {}

    asyncio.run(
        run(
            shared_check=verify,
            with_catalog=True,
            require_read_constraints=True,
            require_query_ref=True,
            extra_query_tables=("main.stations",),
        )
    )


def test_missing_ambiguous_or_incompatible_preflight_never_routes_across_services():
    execute = tool("x", "query-execution/1")
    review = tool("p", "query-preflight/1")
    for tools, readers in [
        ([execute, review], {"x": "a", "p": "b"}),
        ([execute, review, dict(review, name="p2")], {"x": "a", "p": "a", "p2": "a"}),
        ([dict(execute, meta={}), review], {"x": "a", "p": "a"}),
    ]:
        queries = TaskQueries(tools, readers)
        assert queries.executions["x"] is None
        with pytest.raises(ValueError, match="compatible"):
            queries.prepare("x", {}, 1)


def test_suppressed_preflight_cannot_authorize_a_query():
    queries = policy()
    args = dict(request=dict(table="test"))
    preflight(queries, args)
    queries.link_evidence(
        "e0001", dict(tool="aReview", arguments=args, result=dict(status="unavailable"))
    )
    with pytest.raises(ValueError, match="aReview"):
        queries.prepare("aFetch", args, 2)


@pytest.mark.parametrize(
    "patch",
    [
        dict(limit=True),
        dict(limit=2),
        dict(returned_rows=True),
        dict(returned_rows=0),
        dict(rows=[1]),
        dict(truncated=1),
        dict(whole_result_returned=True),
        dict(whole_result_returned=None),
        dict(rows=[], returned_rows=0),
        dict(rows=[{}, {}], returned_rows=2),
    ],
)
def test_contradictory_result_extent_is_rejected(patch):
    data = dict(
        limit=1, returned_rows=1, rows=[{}], truncated=True, whole_result_returned=False
    )
    with pytest.raises(ValueError, match="extent"):
        verify_result_extent({"limit": 1}, {**data, **patch})


@pytest.mark.parametrize("fmt", ["markdown", "html"])
def test_partial_calculation_and_report_keep_query_scope(fmt, tmp_path):
    from data_gateway.agent_documents import EvidenceStore, render_document

    store = EvidenceStore()
    store.add("describe_data_table", {}, dict(status="ok"))
    result = dict(
        status="ok",
        data=dict(
            query_executed=True,
            truncated=True,
            whole_result_returned=False,
            rows=[dict(label="one", n=2, status="ok")],
            returned_rows=1,
            limit=1,
        ),
    )
    key = store.add("renamed", {}, result)
    assert store.items[key]["result"]["status"] == "ok"
    args = dict(
        operation="sum", inputs=[dict(evidence_id=key, pointer="/data/rows/0/n")]
    )
    with pytest.raises(ValueError, match="truncated"):
        store.calculate(args)
    args.update(allow_partial=True)
    calculated = store.calculate(args)
    assert calculated["status"] == "partial"
    derived = store.add("calculate", args, calculated)
    ref = dict(evidence_id=derived, pointer="/value")
    with pytest.raises(ValueError, match="Complete input"):
        store.calculate(dict(operation="sum", inputs=[ref]))
    doc = dict(
        title="范围检查",
        summary="{{part}}",
        citations=[derived],
        sections=[
            dict(heading="结论", body="已返回记录"),
            dict(heading="依据与局限", body="仅部分记录"),
        ],
        metrics=[dict(id="part", label="指标", ref=ref)],
    )
    requirements = resolve_requirements(dict(delivery=dict(format=fmt)))
    report = render_document(doc, store, requirements, tmp_path)
    assert report["has_gaps"] and report["citations"] == [key, derived]
    text = (tmp_path / report["file"]).read_text()
    assert "2.00（部分数据）" in text and "查询已截断" in text
    doc.update(
        charts=[
            dict(
                title="预览",
                kind="bar",
                data=dict(evidence_id=key, pointer="/data/rows"),
                x_pointer="/label",
                series=[dict(label="部分", pointer="/n")],
            )
        ]
    )
    render_document(doc, store, requirements, tmp_path)
    assert "图表仅展示部分数据" in (tmp_path / report["file"]).read_text()


def test_preview_trimming_is_distinct_from_source_truncation():
    from data_gateway.agent_runner import model_view

    for source in (False, True):
        view = model_view(
            "e0001",
            {"status": "ok", "data": "x" * 200},
            limit=100,
            query_truncated=source,
        )
        assert view["truncated"] is True
        assert view["full_result_stored"] is not source
        assert view.get("query_truncated", False) is source
