import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from scripts.check_capstone_navigation import path_from_catalog, query_route


def chain(provider, count=5):
    names = [f"{provider}-{i}" for i in range(count)]
    tools = {}
    for i, name in enumerate(names):
        semantics = dict(companion_tools=names[i + 1 : i + 2])
        if i == 0:
            semantics["exploration"] = dict(role="source-description/1", arguments={})
        tools["key-" + name] = dict(
            name=name,
            annotations=dict(
                readOnlyHint=True, destructiveHint=False, openWorldHint=False
            ),
            progressive=dict(
                provider_id=provider, capability=dict(semantics=semantics)
            ),
        )
    return tools


def test_select_unique_route_with_a_second_directory_service():
    tools = chain("source")
    catalog = dict(tools={**tools, **chain("directory", 3)})
    assert path_from_catalog(catalog) == list(tools)
    catalog["tools"].update(chain("other"))
    assert path_from_catalog(catalog) is None


@pytest.mark.parametrize(
    "case", ["disabled", "cycle", "ambiguous", "cross_provider", "truncated"]
)
def test_incomplete_or_ambiguous_route_stops_before_contract_calls(case):
    tools = chain("source")
    last = tools["key-source-3"]["progressive"]["capability"]
    if case == "disabled":
        tools.pop("key-source-4")
    elif case == "cycle":
        last["semantics"]["companion_tools"] = ["source-1"]
    elif case == "ambiguous":
        tools.update(chain("other"))
    elif case == "cross_provider":
        tools["key-source-4"]["progressive"]["provider_id"] = "other"
    else:
        last["truncated_fields"] = ["companion_tools"]
    client = SimpleNamespace(exact_contracts=AsyncMock())
    assert asyncio.run(query_route(client, dict(tools=tools))) == (
        "no_unique_authorized_path",
        None,
    )
    client.exact_contracts.assert_not_called()
