import asyncio
from contextlib import asynccontextmanager
import hashlib
import json

import pytest

from data_gateway import agent_runner
from data_gateway.agent_environment import GUARDS, EvidenceInvalidated, TaskEnvironment
from data_gateway.task_requirements import resolve_requirements


def provider(prefix):
    meta = {"data-gateway/provider-id": prefix}
    effects = {"readOnlyHint": True, "destructiveHint": False}
    return [
        dict(
            name=prefix + "Info",
            meta={
                **meta,
                "data-gateway/discovery-entry": True,
                "data-gateway/discovery-role": "source-description/1",
            },
            inputSchema={"type": "object", "properties": {}},
            annotations=effects,
        ),
        dict(
            name=prefix + "Read",
            meta=meta,
            annotations=effects,
            inputSchema={
                "type": "object",
                "properties": {k: {"type": "string"} for k in GUARDS | {"term"}},
                "required": sorted(GUARDS | {"term"}),
                "additionalProperties": False,
            },
        ),
    ]


def description(prefix="a", label="historical_copy"):
    origin = dict(
        data_environment=label, source_instance="来源", service_instance=prefix
    )
    constraints = dict(expected_data_environment=label)
    for key in ["service", "source"]:
        constraints["expected_" + key + "_sha256"] = hashlib.sha256(
            json.dumps(origin[key + "_instance"]).encode()
        ).hexdigest()
    return dict(
        status="ok",
        provenance=origin,
        data=dict(
            **origin,
            read_constraints=constraints,
            read_only_api=True,
            environment_basis="service_configuration",
        ),
    )


def test_target_requires_explicit_sample_opt_in():
    assert resolve_requirements().data.expected_data_environment is None
    for label in ("unknown", "synthetic", "recorded_sample"):
        with pytest.raises(ValueError):
            resolve_requirements(overrides=["data.expected_data_environment=" + label])
    assert (
        resolve_requirements(
            {"data": {"allow_synthetic": True}},
            overrides=["data.expected_data_environment=synthetic"],
        ).data.expected_data_environment
        == "synthetic"
    )


def test_require_verified_provider_and_revoke_on_conflict():
    policy = TaskEnvironment("historical_copy", provider("a") + provider("b"))
    first = description()
    policy.accept("aInfo", first)
    assert policy.prepare("aRead", {}) == first["data"]["read_constraints"]
    with pytest.raises(ValueError, match="bInfo"):
        policy.prepare("bRead", {})
    for key in GUARDS:
        with pytest.raises(ValueError, match="conflict"):
            policy.prepare("aRead", {key: None})
    for incorrect in (
        {},
        description("b"),
        description(label="live_production"),
        dict(first, data=[description("b")]),
    ):
        policy.accept("aInfo", first)
        assert policy.accept("aRead", incorrect)["status"] == "unavailable"
        with pytest.raises(ValueError, match="aInfo"):
            policy.prepare("aRead", {})
    policy.accept("aInfo", first)
    policy.prepare("aInfo", {})
    assert not policy.reviewed
    first["data"]["read_constraints"]["expected_source_sha256"] = "f" * 64
    assert policy.accept("aInfo", first)["status"] == "unavailable"


def test_unverified_contracts_excluded():
    one, two = provider("one"), provider("two")
    del one[1]["inputSchema"]["properties"]["expected_service_sha256"]
    two[1]["annotations"]["readOnlyHint"] = False
    policy = TaskEnvironment(
        "historical_copy", one + two + provider("three") + provider("three")
    )
    assert not policy.readers
    assert not policy.permits("threeInfo")
    with pytest.raises(ValueError):
        policy.prepare("oneRead", {})


@pytest.mark.parametrize("target", ["historical_copy", "live_production"])
def test_task_only_dispatches_authorized_reads_and_checks_actual_output(
    tmp_path, monkeypatch, target
):
    calls = []
    tools = provider("changedName") + [
        dict(name="legacy", inputSchema={"type": "object"})
    ]
    info = description("changedName")

    @asynccontextmanager
    async def connect(*args):
        yield None

    class Client:
        def __init__(self, *args):
            pass

        async def request(self, method, params=None):
            if method == "tools/list":
                return {"tools": tools}
            calls.append(params["name"])
            if params["name"] == "changedNameInfo":
                return {"structuredContent": info}
            assert params["arguments"] == dict(
                info["data"]["read_constraints"], term="abc"
            )
            return {
                "structuredContent": dict(
                    status="ok",
                    provenance=description("swapped")["provenance"],
                    data={"note": "wrong-source"},
                )
            }

    class Stub:
        model = kind = "test_stub"
        index = 0

        async def complete(self, messages, definitions):
            assert "wrong-source" not in json.dumps(messages)
            schemas = {
                t["function"]["name"]: t["function"]["parameters"] for t in definitions
            }
            assert "legacy" not in schemas
            assert schemas["changedNameRead"]["required"] == ["term"]
            steps = [
                ("legacy", {}),
                ("changedNameRead", {"term": "abc"}),
                ("changedNameInfo", {}),
                ("changedNameRead", {"term": "abc", "expected_data_environment": None}),
                ("changedNameRead", {"term": "abc"}),
                (
                    "submit_report",
                    dict(
                        title="环境检查",
                        summary="不可用",
                        sections=[
                            dict(heading="结论", body="待查"),
                            dict(heading="依据与局限", body="无可用记录"),
                        ],
                        citations=["e0002" if target == "historical_copy" else "e0001"],
                    ),
                ),
            ]
            name, args = steps[self.index]
            self.index += 1
            return dict(
                role="assistant",
                tool_calls=[
                    dict(
                        id=str(self.index),
                        type="function",
                        function=dict(name=name, arguments=json.dumps(args)),
                    )
                ],
            ), {}

    monkeypatch.setattr(agent_runner, "connect", connect)
    monkeypatch.setattr(agent_runner, "LocalMCPClient", Client)
    req = resolve_requirements({"data": {"expected_data_environment": target}})
    state = asyncio.run(
        agent_runner.run_task("核对", req, None, tmp_path, model=Stub(), max_turns=6)
    )
    assert state["status"] == "complete" and state["delivery"]["has_gaps"]
    assert calls == (
        ["changedNameInfo", "changedNameRead"]
        if target == "historical_copy"
        else ["changedNameInfo"]
    )
    assert "wrong-source" not in (tmp_path / "evidence.json").read_text()


def versioned(prefix):
    tools = provider(prefix)
    tools[1]["inputSchema"]["properties"]["expected_source_revision"] = {
        "type": "string"
    }
    info = description(prefix)
    info["data"]["source_revision_mode"] = "sqlite-v1"
    info["provenance"]["driver"] = "sqlite"
    return tools, info


def read_result(info, revision):
    return dict(
        status="ok", provenance=info["provenance"], data=dict(source_revision=revision)
    )


FIRST = "sqlite-v1:" + "a" * 64
SECOND = "sqlite-v1:" + "b" * 64


def test_version_guard_survives_rediscovery_and_crosses_providers():
    tools, a = versioned("a")
    others, b = versioned("b")
    static = provider("a")[1]
    static["name"] = "static"
    static["meta"]["data-gateway/operation-role"] = "region-resolution/1"
    policy = TaskEnvironment("historical_copy", tools + others + [static])
    policy.accept("aInfo", a)
    assert "expected_source_revision" not in policy.model_schema(tools[1])["properties"]
    with pytest.raises(ValueError, match="Only the task"):
        policy.prepare("aRead", {"expected_source_revision": FIRST})
    assert "expected_source_revision" not in policy.prepare("aRead", {})
    policy.accept("aRead", read_result(a, FIRST))
    policy.prepare("aInfo", {})
    policy.accept("aInfo", a)
    policy.accept("bInfo", b)
    assert "expected_source_revision" not in policy.prepare("static", {})
    policy.accept("static", dict(status="ok", provenance=a["provenance"], data={}))
    for name in ("aRead", "bRead"):
        assert policy.prepare(name, {})["expected_source_revision"] == FIRST
        with pytest.raises(ValueError, match="conflict"):
            policy.prepare(name, {"expected_source_revision": SECOND})
    policy.accept("bRead", read_result(b, FIRST))
    with pytest.raises(EvidenceInvalidated):
        policy.accept("bRead", read_result(b, SECOND))


@pytest.mark.parametrize(
    "reason",
    [
        "source_changed",
        "region_source_changed",
        "source_revision_mismatch",
        "source_revision_unavailable",
        None,
    ],
)
def test_version_failure_stops_task(reason):
    tools, info = versioned("a")
    policy = TaskEnvironment("historical_copy", tools)
    policy.accept("aInfo", info)
    response = read_result(info, None)
    if reason:
        response.update(status="error", error=dict(reason=reason))
    with pytest.raises(EvidenceInvalidated):
        policy.accept("aRead", response)


def test_version_support_must_match_service_and_contract():
    tools, info = versioned("a")
    policy = TaskEnvironment("historical_copy", provider("a"))
    policy.accept("aInfo", info)
    with pytest.raises(ValueError, match="cannot enforce"):
        policy.prepare("aRead", {})
    info["data"]["source_revision_mode"] = "unavailable"
    with pytest.raises(EvidenceInvalidated):
        policy.accept("aInfo", info)
    fresh = TaskEnvironment("historical_copy", tools)
    assert fresh.accept("aInfo", info)["status"] == "unavailable"
    info["provenance"]["driver"] = "dameng"
    fresh.accept("aInfo", info)
    assert "expected_source_revision" not in fresh.prepare("aRead", {})
    assert (
        fresh.accept(
            "aRead", dict(status="ok", provenance=info["provenance"], data={})
        )["status"]
        == "ok"
    )


def test_task_stops_before_report_when_real_sqlite_file_changes(tmp_path, monkeypatch):
    from contextlib import closing
    import sqlite3

    query = pytest.importorskip("epri_query.service")
    path = tmp_path / "isolated.db"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE probe (id INTEGER)")
    service = query.QueryService(
        dict(
            driver="sqlite",
            data_path=str(path),
            source_id="isolated",
            instance_id="service",
            data_environment="synthetic",
            schemas=["main"],
            allowed_tables=["main.probe"],
        )
    )
    tools, _ = versioned("p")
    schema = tools[1]["inputSchema"]
    schema["required"].remove("term")
    del schema["properties"]["term"]
    revisions = []

    @asynccontextmanager
    async def connect(*args):
        yield None

    class Client:
        def __init__(self, *args):
            pass

        async def request(self, method, params=None):
            if method == "tools/list":
                return {"tools": tools}
            if params["name"] == "pInfo":
                return {"structuredContent": service.describe_service()}
            args = params["arguments"]
            if revisions:
                assert args["expected_source_revision"] == revisions[0]
                with closing(sqlite3.connect(path)) as db:
                    db.execute("ALTER TABLE probe ADD COLUMN changed TEXT")
            else:
                assert "expected_source_revision" not in args
            packet = service.search_data_catalog(**args)
            if not revisions:
                revisions.append(packet["data"]["source_revision"])
            else:
                revisions.append(packet["error"]["reason"])
            return {"structuredContent": packet}

    class Stub:
        kind = model = "fixed"
        calls = 0

        async def complete(self, messages, definitions):
            self.calls += 1
            return dict(
                role="assistant",
                tool_calls=[
                    dict(
                        id=str(index),
                        type="function",
                        function=dict(name=name, arguments="{}"),
                    )
                    for index, name in enumerate(
                        ("pInfo", "pRead", "pRead", "submit_report")
                    )
                ],
            ), {}

    monkeypatch.setattr(agent_runner, "connect", connect)
    monkeypatch.setattr(agent_runner, "LocalMCPClient", Client)
    req = resolve_requirements(
        {"data": {"allow_synthetic": True, "expected_data_environment": "synthetic"}}
    )
    stub = Stub()
    state = asyncio.run(
        agent_runner.run_task("检查版本", req, None, tmp_path, model=stub, max_turns=2)
    )
    assert revisions[1:] == ["source_revision_mismatch"]
    assert stub.calls == 1 and state["status"] == "failed"
    assert state["error"]["type"] == "EvidenceInvalidated"
    assert state["tool_calls"] == 3 and state["artifact"] is None
    assert (
        state["reason"] == "evidence_invalidated" and state["evidence_usable"] is False
    )
    last = json.loads((tmp_path / "events.jsonl").read_text().splitlines()[-1])
    assert last["reply"] == {"error": "evidence_invalidated", "repairable": False}
    assert not (tmp_path / "report.html").exists()


@pytest.mark.parametrize("fmt", ["html", "markdown"])
@pytest.mark.parametrize("same_source", [True, False])
def test_report_tracks_each_service_review_and_only_cited_sources(
    tmp_path, fmt, same_source
):
    from data_gateway.agent_documents import EvidenceStore, render_document

    policy = TaskEnvironment(
        "historical_copy", provider("a") + provider("b") + provider("c")
    )
    store = EvidenceStore()
    store.discovery_tools.update(policy.descriptions)

    def record(name, packet):
        args = policy.prepare(name, {} if name.endswith("Info") else {"term": "q"})
        accepted = policy.accept(name, packet)
        key = store.add(name, args, accepted)
        links = policy.link_evidence(key, store.items[key])
        return key, links

    def review(prefix):
        packet = description(prefix)
        if prefix == "b" and not same_source:
            packet["data"]["source_instance"] = packet["provenance"][
                "source_instance"
            ] = "other"
            packet["data"]["read_constraints"]["expected_source_sha256"] = (
                hashlib.sha256(json.dumps("other").encode()).hexdigest()
            )
        key, links = record(prefix + "Info", packet)
        return (
            key,
            links,
            dict(status="ok", provenance=packet["provenance"], data={"value": 1}),
        )

    first, _, a = review("a")
    a1, link = record("aRead", a)
    assert link == dict(source_group=1, source_description_id=first)
    second, _, a = review("a")
    a2, link = record("aRead", a)
    assert link["source_description_id"] == second
    b_info, links, b = review("b")
    assert links["source_group"] == (1 if same_source else 2)
    b1, _ = record("bRead", b)
    unused, _, _ = review("c")
    args = dict(
        operation="sum",
        inputs=[dict(evidence_id=key, pointer="/data/value") for key in (a1, a2, b1)],
    )
    total = store.add("calculate", args, store.calculate(args))
    doc = dict(
        title="引用核验",
        summary="核对服务声明",
        sections=[
            dict(heading="结论", body="仅核对来源"),
            dict(heading="依据与局限", body="独立性待核验"),
        ],
        citations=[total],
    )
    requirements = resolve_requirements(dict(delivery=dict(format=fmt)))
    delivery = render_document(doc, store, requirements, tmp_path)
    assert delivery["citations"] == [first, a1, second, a2, b_info, b1, total]
    assert delivery["independent_source_verified"] is False
    assert [g["service_count"] for g in delivery["source_groups"]] == (
        [2] if same_source else [1, 1]
    )
    body = (tmp_path / delivery["file"]).read_text()
    assert unused not in body
    for entry, read in ((first, a1), (second, a2), (b_info, b1)):
        assert f"自述 {entry} · 调用 {read}" in body
    assert ("多个服务声明同一来源" in body) is same_source
    assert "未验证来源之间的独立性" in body
    store.items[b1]["source_description_id"] = first
    with pytest.raises(ValueError, match="Evidence"):
        render_document(doc, store, requirements, tmp_path)
