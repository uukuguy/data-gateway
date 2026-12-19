import asyncio
from types import SimpleNamespace

import pytest

from data_gateway import measurement_routing as routing


@pytest.mark.parametrize(
    "states,expected",
    [
        ([], "no_complete_window"),
        (["complete"], "ready"),
        (["incomplete", "complete"], "ready"),
        (["incomplete"], "no_complete_window"),
        (["needs_clarification"], "no_complete_window"),
        (["complete", "complete"], "ambiguous_source"),
        (["ambiguous"], "ambiguous_source"),
        (["ambiguous", "complete"], "ambiguous_source"),
    ],
)
def test_only_one_complete_visible_route(monkeypatch, states, expected):
    def tool():
        return SimpleNamespace(
            availability=dict(status="configured", measurement_route="historical_window_v1"),
            input_validator=lambda: SimpleNamespace(is_valid=lambda args: True),
        )

    tools = {str(i): tool() for i in range(len(states))}
    runtime = SimpleNamespace(tools=tools, published=set(tools) | {"prepare"})
    tools["prepare"] = SimpleNamespace(availability={})
    tools["hidden"] = tool()
    seen = []

    async def invoke(get_runtime, name, args):
        seen.append(name)
        return dict(
            status="ok",
            data=dict(window_check=dict(state=states[int(name)])),
            provenance=dict(next_actions=[dict(tool="prepare", arguments={})]),
        )

    monkeypatch.setattr(routing, "invoke_registered", invoke)
    packet = asyncio.run(routing.select(lambda: runtime, runtime, dict(business_goals=["power"])))
    assert packet["data"]["state"] == expected
    assert bool(packet["provenance"]["next_actions"]) == (expected == "ready")
    assert "hidden" not in seen
