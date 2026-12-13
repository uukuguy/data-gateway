import json

import pytest

from data_gateway.agent_tool_guidance import model_descriptions


def tool(name, provider="one", source=False, **semantics):
    return {
        "name": name,
        "description": "Original",
        "inputSchema": {"type": "object"},
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
        "meta": {
            "data-gateway/provider-id": provider,
            "data-gateway/discovery-role": "source-description/1" if source else None,
            "data-gateway/discovery-entry": source,
            "data-gateway/capability": {
                "summary_version": "capability-summary/1",
                "provider_id": provider,
                "name": name,
                "semantics": semantics,
            },
        },
    }


def hints(tools):
    return json.loads(model_descriptions(tools)["read"].split("（选用参考）")[-1])


def test_task_listing_limits_suggestions_and_rebuilds_after_grant_change():
    reader = tool(
        "read",
        companion_tools=["new", "read", "foreign", "write", "new", "hidden"],
        search_aliases=["检索"],
        prerequisites=["先核对范围"],
        unrelated="private",
    )
    write = tool("write")
    write["annotations"]["destructiveHint"] = True
    tools = [
        reader,
        tool("new"),
        write,
        tool("foreign", "two"),
        tool("about", source=True),
    ]
    assert hints(tools) == dict(
        companion_tools=["new"],
        source_description="about",
        search_aliases=["检索"],
        prerequisites=["先核对范围"],
    )
    assert hints([reader, tool("changed", source=True)]) == dict(
        search_aliases=["检索"],
        prerequisites=["先核对范围"],
        source_description="changed",
    )
    assert "source_description" not in hints([*tools, tool("duplicate", source=True)])


def test_missing_mismatched_or_oversize_metadata():
    reader = tool("read", search_aliases=["a" * 512, None], prerequisites="text")
    assert model_descriptions([reader])["read"] == "Original"
    reader["meta"]["data-gateway/capability"]["name"] = "old"
    reader["meta"]["data-gateway/capability"]["semantics"]["search_aliases"] = ["old"]
    assert model_descriptions([reader])["read"] == "Original"
    assert model_descriptions([{"name": "legacy", "description": "Original"}]) == {
        "legacy": "Original"
    }
    with pytest.raises(ValueError, match="Duplicate"):
        model_descriptions([reader, reader])
