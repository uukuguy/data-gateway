import asyncio
from contextlib import asynccontextmanager
import hashlib
import json

import pytest

from data_gateway import agent_runner
from data_gateway.agent_environment import GUARDS, TaskEnvironment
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
