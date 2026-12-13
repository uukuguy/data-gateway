import asyncio
import json

import pytest

from data_gateway.agent_runner import run_task
from data_gateway.progressive_discovery import EXTENSION
from data_gateway.task_requirements import resolve_requirements


@pytest.mark.parametrize("next_call", ["submit_report", "read_again"])
def test_revoke_between_model_request_and_response(monkeypatch, next_call):
    pytest.importorskip("capstone_agent.data_gateway_mcp")
    pytest.importorskip("epri_query.server")
    from scripts.check_capstone_native_grants import PROVIDER, authorize, run

    async def verify(root, token, client, path, gate, reads):
        monkeypatch.setenv("DATA_GATEWAY_TOKEN", token)
        gate.release.set()
        source = PROVIDER + "__describe_service"

        class Model:
            model = kind = "fixed"
            turns = 0

            async def complete(self, messages, definitions):
                self.turns += 1
                name, args = source, {}
                if self.turns == 2:
                    assert json.loads(messages[-1]["content"])["evidence_id"] == "e0001"
                    authorize(root, token, ["unrelated"], [])
                    if next_call == "submit_report":
                        name = next_call
                        args = dict(
                            title="核对",
                            summary="已读取服务自述",
                            sections=[
                                dict(heading="结论", body="仅核对声明"),
                                dict(heading="依据与局限", body="仅合成验证"),
                            ],
                            citations=["e0001"],
                        )
                assert self.turns <= 2
                return {
                    "role": "assistant",
                    "tool_calls": [
                        dict(
                            id=str(self.turns),
                            type="function",
                            function=dict(name=name, arguments=json.dumps(args)),
                        )
                    ],
                }, {}

        output = root / "task"
        state = await run_task(
            "检查授权",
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
            model=Model(),
            mcp_url=json.loads(client.connection_path.read_text())["url"],
            max_turns=3,
        )
        assert (
            state["status"] == "failed"
            and state.get("reason") == "evidence_invalidated"
        ), state.get("error")
        assert state["evidence_usable"] is False and state["artifact"] is None
        assert state["turns"] == 2 and not reads
        events = [
            json.loads(line)
            for line in (output / "mcp-trace.jsonl").read_text().splitlines()
        ]
        calls = [e for e in events if e["method"] == "tools/call"]
        assert len(calls) == (1 if next_call == "submit_report" else 2)
        binding = calls[0]["params"]["meta"][EXTENSION]
        assert binding["access_view_id"] == state["access_view_id"]
        assert binding["expected_publication_revision"] == state["publication_revision"]
        if next_call == "read_again":
            assert not calls[-1]["ok"]
        return {}

    asyncio.run(run(shared_check=verify, require_read_constraints=True))
