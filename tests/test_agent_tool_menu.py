import asyncio
from contextlib import asynccontextmanager
import json

import pytest

from data_gateway import agent_runner
from data_gateway.agent_tool_menu import SELECT, ToolMenu
from data_gateway.task_requirements import resolve_requirements


def catalog():
    return [
        dict(
            name=f"service_{n:02d}",
            description=f"查询 {n}",
            inputSchema={"type": "object"},
            meta={"data-gateway/provider-id": f"provider-{n % 2}"},
        )
        for n in range(60)
    ]


def test_menu_paginates_and_replaces_without_widening_scope():
    tools = catalog()
    defs = [
        agent_runner.function(t["name"], t["description"], t["inputSchema"])
        for t in tools
    ]
    menu = ToolMenu(tools, defs, [], {"service_01"})
    assert menu.enabled
    first = menu.select(dict(query="PROVIDER-0"))
    assert first["total"] == 30 and first["next_offset"] == 8
    names = first["selected"]
    second = menu.select(dict(query="provider-0", offset=first["next_offset"]))
    assert not set(names).intersection(second["selected"])
    assert menu.select({"names": ["service_20"]})["selected"] == ["service_20"]
    with pytest.raises(ValueError):
        menu.select({"names": ["service_40", "hidden"]})
    assert menu.select({"query": "hidden"})["total"] == 0
    assert [d["function"]["name"] for d in menu.definitions()] == [
        "service_01",
        "service_20",
        SELECT,
    ]
    assert not ToolMenu(tools[:1], defs[:1], [], set()).enabled
    defs[0]["function"]["description"] = "a" * 65536
    assert ToolMenu(tools[:1], defs[:1], [], set()).enabled


def test_runner_requires_selection_before_dispatch_and_keeps_local_search_out_of_evidence(
    monkeypatch, tmp_path
):
    tools = catalog()
    tools[-1].update(
        description="新名称",
        annotations={"readOnlyHint": True, "destructiveHint": False},
    )
    tools[-1]["meta"]["data-gateway/discovery-entry"] = True
    tools[-1]["meta"]["data-gateway/capability"] = {
        "name": "service_59",
        "provider_id": "provider-1",
        "summary_version": "capability-summary/1",
        "semantics": {"search_aliases": ["查找目录"]},
    }
    dispatched = []

    @asynccontextmanager
    async def connect(*args):
        yield None

    class Client:
        def __init__(self, *args):
            pass

        async def request(self, method, params=None):
            if method == "tools/list":
                return {"tools": tools}
            dispatched.append(params["name"])
            return {"structuredContent": {"status": "ok", "data": {}}}

    class Stub:
        model = kind = "fixed"
        turn = 0

        async def complete(self, messages, definitions):
            names = [d["function"]["name"] for d in definitions]
            self.turn += 1
            if self.turn == 1:
                assert SELECT in names and "service_59" not in names
                calls = [(SELECT, {"query": "查找目录"}), ("service_59", {})]
            elif self.turn == 2:
                assert (
                    not dispatched
                    and "service_59" in names
                    and "service_58" not in names
                )
                assert json.loads(messages[-1]["content"])["repairable"]
                calls = [("service_59", {}), (SELECT, {"names": ["service_00"]})]
            else:
                assert "service_00" in names and "service_59" not in names
                calls = [
                    (
                        "submit_report",
                        dict(
                            title="核对",
                            summary="目录已返回",
                            sections=[
                                dict(heading="结论", body="已核对"),
                                dict(heading="依据与局限", body="仅测试"),
                            ],
                            citations=["e0001"],
                        ),
                    )
                ]
            return dict(
                role="assistant",
                tool_calls=[
                    dict(
                        id=str(i),
                        type="function",
                        function=dict(name=n, arguments=json.dumps(args)),
                    )
                    for i, (n, args) in enumerate(calls)
                ],
            ), {}

    monkeypatch.setattr(agent_runner, "connect", connect)
    monkeypatch.setattr(agent_runner, "LocalMCPClient", Client)
    state = asyncio.run(
        agent_runner.run_task(
            "核对", resolve_requirements(), None, tmp_path, model=Stub(), max_turns=3
        )
    )
    assert state["status"] == "complete", state.get("error")
    assert dispatched == ["service_59"] and state["data_queries"] == 0
    assert list(json.loads((tmp_path / "evidence.json").read_text())) == ["e0001"]
    trace = [
        json.loads(line)
        for line in (tmp_path / "model-trace.jsonl").read_text().splitlines()
    ]
    assert ["service_59" in row["active_tools"] for row in trace] == [
        False,
        True,
        False,
    ]
