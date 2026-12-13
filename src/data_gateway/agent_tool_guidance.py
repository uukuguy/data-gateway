"""Project provider hints from the tools remaining after task authorization."""

import json
from collections import defaultdict

from .agent_environment import description_provider
from .capability_summary import discovery_entry


def _provider(tool):
    provider = (tool.get("meta") or {}).get("data-gateway/provider-id")
    if (
        isinstance(provider, str)
        and provider.strip()
        and discovery_entry(True, tool.get("annotations"))
    ):
        return provider
    return None


def _hints(tool, provider, providers):
    summary = tool["meta"].get("data-gateway/capability")
    if not (
        isinstance(summary, dict)
        and summary.get("summary_version") == "capability-summary/1"
        and summary.get("name") == tool["name"]
        and summary.get("provider_id") == provider
        and isinstance(summary.get("semantics"), dict)
    ):
        return {}
    semantics = summary["semantics"]
    hints = {}
    # Use only public names already resolved by the gateway, never native aliases.
    for key in (
        "companion_tools",
        "prerequisites",
        "out_of_scope",
        "applicable_questions",
        "search_aliases",
    ):
        values = semantics.get(key)
        if not isinstance(values, list):
            continue
        for value in values[:6]:
            if not isinstance(value, str) or not value.strip() or len(value) > 256:
                continue
            if key == "companion_tools" and (
                value == tool["name"] or providers.get(value) != provider
            ):
                continue
            if value in hints.get(key, []):
                continue
            candidate = {**hints, key: [*hints.get(key, []), value]}
            if len(json.dumps(candidate, ensure_ascii=False).encode()) <= 1024:
                hints = candidate
    return hints


def model_descriptions(tools):
    providers = {}
    entries = defaultdict(list)
    for tool in tools:
        name = tool["name"]
        if name in providers:
            raise ValueError("Duplicate MCP tool name in task listing")
        providers[name] = _provider(tool)
        if provider := description_provider(tool):
            entries[provider].append(name)

    descriptions = {}
    for tool in tools:
        name = tool["name"]
        description = tool.get("description") or ""
        provider = providers[name]
        if provider:
            hints = _hints(tool, provider, providers)
            sources = entries[provider]
            if len(sources) == 1 and sources[0] != name:
                hints["source_description"] = sources[0]
            if hints:
                description += "\n服务声明（选用参考）" + json.dumps(
                    hints, ensure_ascii=False
                )
        descriptions[name] = description
    return descriptions
