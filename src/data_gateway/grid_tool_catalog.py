"""Compatibility views derived from the provider contracts; no separate membership list."""
from .default_installation import definitions
PLATFORM_TOOLS=frozenset({'discover_gateway','describe_gateway_contract','discover_business_services','discover_data_capabilities','check_gateway_contract'})
GRID_TOOLSETS={d['id']:{'title':d['title'],'description':d['description'],'tools':[t['name'] for t in d['tools']]} for d in definitions()}


def selection(profile, settings=None):
    """Apply a startup selection without confusing disabled and unavailable."""
    policy = getattr(settings, "tool_selection", None)
    groups = policy.toolsets if policy else {}
    tools = policy.tools if policy else {}
    members = {name: key for key, group in GRID_TOOLSETS.items() for name in group["tools"]}
    disabled = {name: "toolset_disabled" if not groups.get(owner, True) else "tool_disabled"
                for name, owner in members.items()
                if not groups.get(owner, True) or not tools.get(name, True)}
    profile["platform_tools"] = sorted(PLATFORM_TOOLS)
    profile["toolsets"] = [{"id": key, **group, "enabled": groups.get(key, True)} for key, group in GRID_TOOLSETS.items()]
    profile["published_tools"] = [n for n in profile["published_tools"] if n not in disabled]
    profile["configured_tools"] = [n for n in profile["configured_tools"] if n not in disabled]
    profile["unpublished_tools"] = sorted(disabled)
    for name, reason in disabled.items():
        previous = profile["tool_availability"][name]
        profile["tool_availability"][name] = {**previous, "configuration_status": previous["status"], "status": "disabled", "reason": reason}
    return profile
