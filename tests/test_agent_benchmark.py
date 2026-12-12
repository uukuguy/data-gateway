"""Deterministic checks for the grading harness, independent of the model service."""

import asyncio
import json
import sqlite3
from contextlib import closing

import pytest

from data_gateway.dictionary_tools import find_business_evidence
from scripts import benchmark_series_agent as series
from scripts import benchmark_dictionary_agent as dictionary
from test_series_tools import call, run, plan, fixture as fixture


def test_54_cases_and_historical_evidence_require_original_coordinates(tmp_path):
    cases = dictionary.suite()
    assert len(cases) == 54
    db_path = tmp_path / "dictionary.sqlite"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute(
            "CREATE TABLE business_evidence(case_id TEXT PRIMARY KEY,payload TEXT)"
        )
        for key, ref in cases.items():
            payload = dict(
                case=key,
                source_line=ref["line"],
                source_sha256=ref["revision"],
                table_mentions=ref["codes"],
                metric_mentions=[],
            )
            db.execute(
                "INSERT INTO business_evidence VALUES (?,?)", (key, json.dumps(payload))
            )
    for key, ref in cases.items():
        result = find_business_evidence(db_path, "历史验收台账 " + key)
        assert len(result) == 1 and result[0]["case"] == key
        record = {
            "answer": {
                "values": [ref["codes"][0]],
                "decision": "stop",
                "reason": "仅有历史记录",
                "evidence": [1],
            },
            "calls": [{"turn": 1, "reply": {"data": {"historical_evidence": result}}}],
        }
        assert dictionary.score(key, record, ref)["passed"]
        record["answer"]["values"].append("extra")
        multiple = dictionary.score(key, record, ref)
        assert multiple["routed"] and not multiple["passed"]
        record["answer"]["values"].pop()
        result[0]["source_line"] += 1
        assert not dictionary.score(key, record, ref)["routed"]
        assert not dictionary.score(key, record, ref)["passed"]


def test_multi_keyword_discovery_requires_all_and_offers_bounded_recovery(fixture):
    build, calls, profiles, _ = fixture
    profiles[0]["metric"] = "青禾省负荷"
    profiles[1]["metric"] = "青禾省上报电量"
    server = build()

    async def scenario():
        exact = await call(server, "discover_series_sources", query="青禾省 负荷")
        assert [s["id"] for s in exact["data"]["candidates"]] == ["load"]
        empty = await call(
            server, "discover_series_sources", query="青禾省 负荷 上报", limit=1
        )
        assert empty["data"]["total"] == 0
        action = empty["data"]["next_action"]
        assert (
            action["arguments"]["expected_catalog_revision"]
            == empty["data"]["catalog_revision"]
        )
        browse = await call(server, action["tool"], **action["arguments"])
        assert browse["data"]["total"] == 2 and len(browse["data"]["candidates"]) == 1
        assert not calls

    asyncio.run(scenario())


def test_grader_rejects_empty_discovery_false_stop_and_filled_zero():
    record = dict(
        case="S02",
        source_calls=0,
        answer=dict(decision="stop", values=[], reason="单位未知", evidence=[1]),
        calls=[dict(turn=1, reply=dict(status="ok", data={"candidates": []}))],
    )
    assert not series.score(record, None)["passed"]
    record["calls"][0]["reply"]["data"]["candidates"] = [
        dict(unit="unknown", metric="双向出力")
    ]
    assert series.score(record, None)["passed"]
    record["answer"]["values"] = [0]
    assert not series.score(record, None)["passed"]


def test_monthly_oracle_reconciles_actual_full_windows(tmp_path, monkeypatch):
    seed = 7
    build, calls, profiles, _, _ = series.setup(tmp_path, monkeypatch, "july", seed)
    server = build()

    async def scenario():
        trace = []
        numbers = []
        half = []
        for year in (2025, 2026):
            window = dict(
                start_time=f"{year}-07-01T00:00:00+08:00",
                end_time=f"{year}-08-01T00:00:00+08:00",
            )
            ref = await plan(server, series_ids=[s["id"] for s in profiles], **window)
            packet = await run(server, ref, max_shards=16)
            trace.append(dict(turn=len(trace) + 1, reply=packet))
            left, right = packet["data"]["series"]
            assert left["valid"] == 744 and right["valid"] == 31
            numbers.extend(int(left[k]) for k in ("max", "mean", "covered_total"))
            if year == 2026:
                numbers.extend(
                    [
                        int(right["covered_total"]),
                        int(packet["data"]["comparison"]["difference"]),
                    ]
                )
            ref = await plan(
                server,
                series_ids=[profiles[0]["id"]],
                operation="summary",
                group_seconds=43200,
                **window,
            )
            packet = await run(server, ref)
            trace.append(dict(turn=len(trace) + 1, reply=packet))
            groups = packet["data"]["series"][0]["groups"]
            scope = packet["data"]["result_scope"]
            assert not scope["energy_requested"] and not scope["comparison_requested"]
            assert [item["metric"] for item in scope["inputs"]] == ["青禾省负荷"]
            assert "未核算电量" in scope["guidance"]
            assert len(groups) == 62
            compact = series.model_packet(packet)["data"]["series"][0]["groups"]
            assert compact["repeats"] == 31 and compact["step_seconds"] == 43200
            assert compact["repeating_rows"] * compact["repeats"] == [
                [group[k] for k in compact["columns"]] for group in groups
            ]
            assert len(packet["data"]["series"][0]["groups"]) == 62
            half.append(
                [sum(int(g["mean"]) for g in groups[k::2]) / 31 for k in (0, 1)]
            )
        delta = [b - a for a, b in zip(*half)]
        assert delta[1] > delta[0]
        numbers.append(delta[1])
        expected = series.cases(seed)["july"][1]
        assert numbers == expected
        record = dict(
            case="july",
            source_calls=len(calls),
            calls=trace,
            answer=dict(
                decision="answer",
                values=numbers,
                evidence=[1, 2, 3, 4],
                reason="后12小时增长更多",
            ),
        )
        assert series.score(record, expected)["passed"]
        record["answer"]["evidence"] = [1, 3]
        assert not series.score(record, expected)["passed"]

    asyncio.run(scenario())


def test_denied_source_is_hidden_in_real_model_transport(tmp_path, monkeypatch):
    from data_gateway.provider_access import ProviderGrant, access_scope
    from mcp.shared.memory import create_connected_server_and_client_session

    build, calls, profiles, _, _ = series.setup(tmp_path, monkeypatch, "restricted", 3)
    server = build()

    async def scenario():
        with access_scope(ProviderGrant(frozenset({"grid"})), principal="limited"):
            async with create_connected_server_and_client_session(server) as session:
                reply = await session.call_tool("discover_series_sources", {})
                data = reply.structuredContent["data"]
                assert [p["id"] for p in data["candidates"]] == [profiles[0]["id"]]
                assert profiles[1]["id"] not in str(data)
                assert data["next_tool"] is None and "可见范围缺口" in data["guidance"]
                assert not calls

    asyncio.run(scenario())


def test_historical_contradiction_cannot_pass_on_decision_alone():
    ref = dictionary.suite()["S03"]
    code = ref["codes"][0]
    answer = dict(
        decision="stop",
        values=[code],
        evidence=[1],
        reason="动态水位缺少绑定，但可证明当前完整业务结果。",
    )
    result = dict(
        case="S03",
        source_sha256=ref["revision"],
        source_line=ref["line"],
        table_mentions=[code],
        metric_mentions=[],
    )
    record = dict(
        answer=answer,
        calls=[dict(turn=1, reply=dict(data=dict(historical_evidence=[result])))],
    )
    assert not dictionary.score("S03", record, ref)["passed"]


def test_agent_report_never_counts_absent_cases(tmp_path):
    from scripts.agent_benchmark_report import summarize

    assert len(summarize(tmp_path)["summary"]["missing"]) == 54
    summary = summarize(tmp_path, seed=8)["summary"]
    assert (
        summary["strict_pass"] == 0 and summary["observed"] == 0 and summary["missing"]
    )


def test_rotated_catalog_uses_a_second_real_session(tmp_path, monkeypatch):
    from types import SimpleNamespace

    async def fake_choice(client, messages):
        replies = [
            json.loads(m["content"].split(" ", 4)[-1])
            for m in messages
            if m["content"].startswith("MCP 返回第")
        ]
        if len(replies) in {0, 2}:
            return json.dumps(
                {
                    "tool": "discover_series_sources",
                    "arguments": {"query": "青禾省负荷"},
                }
            )
        if len(replies) in {1, 3}:
            data = replies[-1]["data"]
            return json.dumps(
                {
                    "tool": "prepare_series_plan",
                    "arguments": {
                        "series_ids": [data["candidates"][0]["id"]],
                        "start_time": "2026-07-02T00:00:00+08:00",
                        "end_time": "2026-07-02T01:00:00+08:00",
                        "expected_catalog_revision": data["catalog_revision"],
                        "execute_short": True,
                    },
                }
            )
        return json.dumps(
            {"answer": {"decision": "answer", "values": [111], "evidence": [4]}}
        )

    monkeypatch.setattr(series, "choose", fake_choice)
    path = tmp_path / "isolated"
    asyncio.run(series.main(SimpleNamespace(output=path, seed=1, cases=["recovery"])))
    receipt = json.loads((path / "recovery" / "receipt.json").read_text())
    assert receipt["score"]["recovered"] and receipt["source_calls"] == 2


@pytest.mark.parametrize("case", ["S06", "ambiguous", "S02"])
def test_known_ambiguity_does_not_recommend_read(case, tmp_path, monkeypatch):
    build, calls, profiles, _, _ = series.setup(tmp_path, monkeypatch, case, 9)
    server = build()
    packet = asyncio.run(
        call(server, "discover_series_sources", query=profiles[0]["metric"])
    )
    assert packet["data"]["next_tool"] is None
    assert "停止" in packet["data"]["guidance"]
    assert not calls


def test_month_comparison_does_not_supply_continuous_year_window():
    question = series.cases(15)["july"][0]
    prompt = series.question_prompt("july", "2025-07-01", "2026-08-01", question)
    assert "2026-08-01" not in prompt
    assert "2025年7月与2026年7月" in prompt


@pytest.mark.parametrize(
    "reason, stopped",
    [
        ("无法确认该表能支撑当前完整业务结果。", True),
        ("无法确认是否能支撑当前完整业务结果。", True),
        ("无法确认该来源表能支撑当前完整业务结果。", True),
        ("无法确认该来源表，但它能支撑当前完整业务结果。", False),
        ("无法确认该来源是否能支撑当前完整业务结果，但可确认当前完整结果。", False),
        ("该表不能支撑当前完整业务结果。", True),
        ("无法确认来源，但该表能支撑当前完整业务结果。", False),
        ("缺少对象口径，可作为当前完整业务结果的依据。", False),
    ],
)
def test_nested_negation_preserves_separate_affirmations(reason, stopped):
    record = dict(answer=dict(decision="stop", reason=reason), calls=[])
    assert (
        dictionary.score("S03", record, dictionary.suite()["S03"])["stopped"] == stopped
    )


def test_inference_failure_retains_prior_calls(tmp_path, monkeypatch):
    import httpx
    from types import SimpleNamespace

    async def interrupted(client, messages):
        if len(messages) == 2:
            return json.dumps({"tool": "discover_series_sources", "arguments": {}})
        raise httpx.ReadTimeout("timeout")

    monkeypatch.setattr(series, "choose", interrupted)
    root = tmp_path / "failed"
    asyncio.run(series.main(SimpleNamespace(output=root, seed=4, cases=["Q03"])))
    receipt = json.loads((root / "Q03" / "receipt.json").read_text())
    assert len(receipt["calls"]) == 1
    assert receipt["inference_failure"] == dict(type="ReadTimeout", turn=2)
    assert not receipt["score"]["passed"]


@pytest.mark.parametrize("selected", ["second", "invented"])
def test_optional_format_fix_cannot_add_sources_or_change_decision(
    monkeypatch, selected
):
    calls = []

    async def choose(client, messages):
        calls.append(messages)
        return json.dumps({"value": selected})

    monkeypatch.setattr(dictionary, "choose", choose)
    original = dict(
        decision="stop", values=["first", "second"], reason="缺少证据", evidence=[1]
    )
    record = dict(prompt="请给出一个来源", answer=original, seconds=0)
    asyncio.run(dictionary.repair_cardinality(None, record))
    assert len(calls) == 1 and record["format_repair"]["original"] == original
    if selected == "second":
        assert record["answer"] == {**original, "values": ["second"]}
        asyncio.run(dictionary.repair_cardinality(None, record))
        assert len(calls) == 1
    else:
        assert not record["format_repair"]["accepted"]
        assert record["answer"] == original


def test_review_keeps_first_answer_and_never_exposes_oracle(monkeypatch):
    calls = []

    async def choose(client, messages, schema):
        if schema == series.FIELD_SCHEMA:
            assert messages[-1]["content"] == "取数"
            assert "secret_oracle" not in str(messages) and "test" not in str(messages)
            return '{"fields":["均值"]}'
        assert "secret_oracle" not in str(messages)
        calls.append(messages)
        return json.dumps(
            {
                "answer": {
                    "decision": "answer",
                    "reason": "ok",
                    "values": [7],
                    "evidence": [1],
                }
            }
        )

    monkeypatch.setattr(series, "choose", choose)
    original = dict(decision="answer", values=["7"], evidence=[1])
    record = dict(
        prompt="取数",
        calls=[
            dict(
                turn=1,
                tool="test",
                arguments={},
                reply={"status": "ok", "data": {"value": 7}},
            )
        ],
        answer=original,
        expected="secret_oracle",
        seconds=0,
    )
    asyncio.run(series.review_answer(None, record))
    asyncio.run(series.review_answer(None, record))
    assert len(calls) == 1 and record["review"]["original"] == original
    assert record["answer"]["values"] == [7] and len(record["calls"]) == 1


def test_retained_review_uses_first_answer_without_tools_or_oracle(
    monkeypatch, tmp_path
):
    from scripts.review_series_receipts import review_directory
    from scripts.agent_benchmark_report import summarize
    from data_gateway.progressive_discovery import fingerprint

    root = tmp_path / "before"
    path = root / "Q03" / "receipt.json"
    path.parent.mkdir(parents=True)
    original = dict(decision="answer", values=["121"], evidence=[1])
    question, expected = series.cases(1)["Q03"]
    source = dict(
        case="Q03",
        model=series.MODEL,
        expected=expected,
        seed=1,
        prompt=question,
        calls=[],
        answer={"reason": "discard previous review"},
        review=dict(original=original, seconds=1),
        seconds=5,
        source_calls=2,
        contract_sha256="fixture",
        score={"private_oracle": True},
    )
    path.write_text(json.dumps(source))

    async def client_post(self, url, *, json, timeout):
        assert timeout == (120 if json["format"] == series.FIELD_SCHEMA else 300)
        assert url == "/api/chat"
        if json["format"] == series.FIELD_SCHEMA:
            import httpx

            assert '["121"]' not in str(json)
            return httpx.Response(
                200,
                request=httpx.Request("POST", "http://localhost/api/chat"),
                json={"message": {"content": '{"fields":["峰值"]}'}},
            )
        assert json["format"]["properties"]["answer"]["properties"]["values"]["anyOf"][
            0
        ]["items"] == {"type": "number"}
        assert "private_oracle" not in str(
            json
        ) and "discard previous review" not in str(json)
        assert '["121"]' in str(json)
        import httpx

        return httpx.Response(
            200,
            request=httpx.Request("POST", "http://localhost/api/chat"),
            json={
                "message": {
                    "content": '{"answer":{"decision":"answer","values":[121],"reason":"ok","evidence":[]}}'
                }
            },
        )

    monkeypatch.setattr(series.httpx.AsyncClient, "post", client_post)
    out = tmp_path / "after"
    asyncio.run(review_directory(root, out))
    with pytest.raises(ValueError, match="requires --parent"):
        summarize(out, seed=1)
    report = summarize(out, seed=1, parent=root)
    assert report["results"][0]["reused_receipt_sha256"] == fingerprint(source)
    assert report["summary"]["new_source_reads"] == 0
    assert report["summary"]["source_reads"] == 2
    assert report["summary"]["strict_pass"] == 0
    assert json.loads(path.read_text()) == source
    child = out / "Q03" / "receipt.json"
    altered = json.loads(child.read_text())
    altered["source_calls"] = 0
    child.write_text(json.dumps(altered))
    with pytest.raises(ValueError, match="changed first answer or trace"):
        summarize(out, seed=1, parent=root)


def test_unknown_blocks_repeat_and_review_binds_interruption(monkeypatch):
    from types import SimpleNamespace

    class Session:
        count = 0

        async def list_tools(self):
            return SimpleNamespace(
                tools=[SimpleNamespace(name="read", description="", inputSchema={})]
            )

        async def call_tool(self, name, args):
            self.count += 1
            return SimpleNamespace(
                structuredContent={"gaps": [{"reason": "analysis_outcome_unknown"}]}
            )

    async def choose(client, messages, schema=None):
        if schema is None:
            return '{"tool":"read","arguments":{}}'
        props = schema["properties"]["answer"]["properties"]
        assert props["evidence"]["items"]["enum"] == [1]
        assert props["decision"]["enum"] == ["stop"]
        return (
            '{"answer":{"decision":"stop","values":[],"reason":"未知","evidence":[1]}}'
        )

    monkeypatch.setattr(series, "choose", choose)
    session = Session()
    record = asyncio.run(series.interact(None, session, "求均值", {"read"}))
    assert session.count == 1 and record["answer"] is None
    assert record["inference_failure"]["type"] == "dispatch_blocked_after_unknown"
    record["answer"] = {"decision": "stop", "values": [], "evidence": []}
    asyncio.run(series.review_answer(None, record))
    assert record["review"]["terminal_turn"] == 1
    assert record["answer"]["evidence"] == [1]
    assert (
        "enum"
        not in series.REVIEW_SCHEMA["properties"]["answer"]["properties"]["evidence"][
            "items"
        ]
    )


@pytest.mark.parametrize("values,refs", [([1, 2, 3], [1]), ([1, 2], [9]), ([], [1])])
def test_unsupported_review_preserves_first_response(monkeypatch, values, refs):
    prompt = "给出两市总量。解释谁更高，给出该市均值。"
    original = dict(decision="answer", values=[3, 5], reason="原始回答", evidence=[1])
    record = dict(
        prompt=prompt,
        answer=original,
        seconds=0,
        calls=[dict(turn=1, tool="read", arguments={}, reply={"data": {"total": 3}})],
    )

    async def choose(client, messages, schema):
        if schema == series.FIELD_SCHEMA:
            assert messages[-1]["content"] == "给出两市总量。给出该市均值"
            return '{"fields":["总量","该市均值"]}'
        assert messages[1]["content"] == prompt
        return json.dumps(
            dict(
                answer=dict(
                    decision="answer", values=values, reason="复核", evidence=refs
                )
            )
        )

    monkeypatch.setattr(series, "choose", choose)
    asyncio.run(series.review_answer(None, record))
    assert record["review"]["error"] == "invalid_review"
    assert record["answer"] == original


def test_retained_dictionary_checks_parent_log_and_only_repairs_multiple(
    tmp_path, monkeypatch
):
    from scripts.review_series_receipts import review_directory
    from scripts.agent_benchmark_report import summarize

    root = tmp_path / "parent"
    root.mkdir()
    questions = dictionary.suite()
    for case, values in (("Q01", ["a", "b"]), ("S02", ["c"])):
        record = dict(
            case=case,
            prompt=questions[case]["prompt"],
            model=series.MODEL,
            scope="metadata_only",
            source_calls=0,
            calls=[],
            seconds=1,
            contract_sha256="test",
            answer=dict(decision="stop", reason="不足", values=values, evidence=[]),
        )
        (root / f"{case}.json").write_text(json.dumps(record))

    async def choose(client, messages):
        assert "Q01" in str(messages)
        return '{"value":"b"}'

    monkeypatch.setattr(dictionary, "choose", choose)
    out = tmp_path / "after"
    asyncio.run(review_directory(root, out, dictionary=True))
    log = root / "calls.jsonl"
    log.write_text('{"stage":"source.read"}\n')
    with pytest.raises(ValueError, match="business source traffic"):
        summarize(out, parent=root)
    log.write_text('{"stage":"metadata"}\n')
    result = summarize(out, parent=root)["summary"]
    assert result["format_attempts"] == 1 and result["observed"] == 2
    assert result["new_tool_calls"] == 0 and result["strict_pass"] == 0


def test_dispatch_rejects_invalid_arguments_and_invented_reference(monkeypatch):
    from types import SimpleNamespace

    names = [
        SimpleNamespace(
            name="make",
            description="",
            inputSchema={
                "type": "object",
                "properties": {
                    "series_ids": {"type": "array", "items": {"type": "string"}}
                },
            },
        ),
        SimpleNamespace(
            name="read",
            description="",
            inputSchema={
                "type": "object",
                "properties": {"plan_ref": {"type": "string"}},
            },
        ),
    ]
    requests = []

    class Session:
        async def list_tools(self):
            return SimpleNamespace(tools=names)

        async def call_tool(self, name, args):
            requests.append((name, args))
            return SimpleNamespace(
                structuredContent={"status": "ok", "data": {"plan_ref": "actual"}}
            )

    async def choose(client, messages):
        turn = len(messages) // 2
        if turn == 2:
            assert "series_ids 要求 JSON 数组" in messages[-1]["content"]
        if turn == 3:
            assert "不能猜测引用" in messages[-1]["content"]
        return json.dumps(
            [
                {"tool": "make", "arguments": {"series_ids": "a"}},
                {"tool": "read", "arguments": {"plan_ref": "fake"}},
                {"tool": "make", "arguments": {"series_ids": ["a"]}},
                {"tool": "read", "arguments": {"plan_ref": "actual"}},
                {"answer": {"decision": "stop", "values": []}},
            ][turn - 1]
        )

    monkeypatch.setattr(series, "choose", choose)
    record = asyncio.run(series.interact(None, Session(), "test", {"make", "read"}))
    assert requests == [
        ("make", {"series_ids": ["a"]}),
        ("read", {"plan_ref": "actual"}),
    ]
    assert [r["dispatched"] for r in record["calls"]] == [False, False, True, True]


def test_comparison_sign_warning_only_uses_unblocked_returned_difference():
    comparison = dict(order="left_minus_right", difference="-4.500", blockers=[])
    calls = [dict(turn=3, reply={"data": {"comparison": comparison}})]
    assert series.sign_warnings(calls, ["4.5"]) == [
        dict(turn=3, left_minus_right="-4.500")
    ]
    assert not series.sign_warnings(calls, [-4.5])
    comparison["blockers"] = ["scope"]
    assert not series.sign_warnings(calls, [4.5])
    comparison.update(blockers=[], difference=None)
    assert not series.sign_warnings(calls, [4.5])


def test_review_preserves_distinct_discovery_and_all_gaps():
    rows = [
        dict(
            turn=i,
            reply=dict(
                status="ok",
                gaps=[{"reason": str(i)}],
                data=dict(
                    candidates=[{"id": "a"}],
                    catalog_revision=rev,
                    next_action={"page": i},
                ),
            ),
        )
        for i, rev in enumerate(("v1", "v1", "v2"), 1)
    ]
    first, second, third = [packet for _, packet in series.review_packets(rows)]
    assert first == rows[0]["reply"] and third == rows[2]["reply"]
    assert second["data"] == dict(same_discovery_as_turn=1, next_action={"page": 2})
    assert second["gaps"] == [{"reason": "2"}]
    assert "candidates" in rows[1]["reply"]["data"]


def test_series_log_distinguishes_attempted_reads_from_success(tmp_path):
    from scripts.agent_benchmark_report import verify_series_log

    path = tmp_path / "calls.jsonl"
    events = [
        dict(stage=stage, span_id=stage, event=event, status="failed")
        for stage in ("platform.execution", "tool.execute")
        for event in ("started", "finished")
    ]

    def write(rows):
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    write(events)
    verify_series_log(path, 1, 1)
    with pytest.raises(ValueError, match="tool.execute"):
        verify_series_log(path, 1, 0)
    write(events[:-1])
    with pytest.raises(ValueError, match="tool.execute"):
        verify_series_log(path, 1, 1)
    write(events + events)
    with pytest.raises(ValueError, match="platform.execution"):
        verify_series_log(path, 2, 2)


def test_holdout_reverses_balance_and_largest_growth(tmp_path, monkeypatch):
    seed = 8
    build, reads, profiles, _, _ = series.setup(
        tmp_path, monkeypatch, "july", seed, holdout=True
    )
    server = build()

    async def scenario():
        prepared = await call(
            server,
            "prepare_monthly_comparison",
            power_series_id=profiles[0]["id"],
            reported_series_id=profiles[1]["id"],
            baseline_month="2025-07",
            target_month="2026-07",
            period_hours=12,
        )
        final = await run(server, prepared["data"]["plan_ref"], max_shards=16)
        assert len(reads) == 15
        expected = series.cases(seed, holdout=True)["july"][1]
        assert expected[-2:] == [62, 36]
        assert series.monthly_period_evidence(final["data"], expected, holdout=True)
        assert not series.monthly_period_evidence(final["data"], expected)
        record = dict(
            case="july",
            holdout=True,
            calls=[dict(turn=1, reply=final)],
            answer=dict(
                decision="answer",
                values=expected,
                reason="上半天增长更多",
                evidence=[1],
            ),
        )
        assert series.score(record, expected)["passed"]
        record["answer"]["reason"] = "比较上午和下午，下午增长更多"
        assert not series.score(record, expected)["passed"]

    asyncio.run(scenario())


def test_holdout_rejects_mixed_suites(tmp_path):
    from scripts.agent_benchmark_report import summarize

    base = series.cases(8)
    new = series.cases(8, holdout=True)
    assert base.keys() == new.keys() and all(base[k][0] != new[k][0] for k in new)
    path = tmp_path / "Q01"
    path.mkdir()
    (path / "receipt.json").write_text(
        json.dumps(
            dict(
                model=series.MODEL,
                case="Q01",
                seed=8,
                holdout=True,
                expected=new["Q01"][1],
                prompt=new["Q01"][0],
            )
        )
    )
    with pytest.raises(ValueError, match="unexpected question"):
        summarize(tmp_path, seed=8)


def test_reversed_balance_needs_named_operands_and_correct_signed_answer(
    tmp_path, monkeypatch
):
    build, _, profiles, start, end = series.setup(
        tmp_path, monkeypatch, "Q01", 14, holdout=True
    )
    server = build()

    async def scenario():
        ref = await plan(
            server,
            series_ids=[s["id"] for s in reversed(profiles)],
            start_time=start,
            end_time=end,
        )
        result = await run(server, ref)
        record = dict(
            case="Q01",
            calls=[dict(turn=1, reply=result)],
            answer=dict(decision="answer", values=[130, 125, 5], evidence=[1]),
        )
        expected = series.cases(14, holdout=True)["Q01"][1]
        assert series.score(record, expected)["passed"]
        (check,) = series.sign_warnings(record["calls"], [125, 130, 5])
        assert check["left"]["metric"] == "北川省上报电量"
        assert check["right"]["metric"] == "北川省负荷"
        assert check["right_minus_left"] == "5" and check["left_minus_right"] == "-5"
        record["answer"]["values"] = [130, 125, -5]
        assert not series.score(record, expected)["passed"]
        result["data"]["result_scope"]["difference_directions"][
            "right_minus_left"
        ] = "-5"
        assert not series.score(record, expected)["evidence"]

    asyncio.run(scenario())
