"""Select one authorized, complete historical measurement plan without mixing providers."""

from .contracts import gap, result
from .platform_execution import invoke_registered
from .toolset_runtime import response_value

GUIDE = (
    "查询指定对象和日期的量测，先用 discover_data_capabilities 传 object_name、business_goals、"
    "start_time、end_time、sample_minutes。按返回的 next_actions 取数。单库缺分区不代表其他来源缺测。"
)


def routes(runtime):
    for name in sorted(runtime.published):
        tool = runtime.tools[name]
        if tool.availability.get("measurement_route") != "historical_window_v1":
            continue
        if tool.availability.get("status") != "configured":
            continue
        yield name


async def select(get_runtime, visible, arguments):
    plans, checks = [], []
    for name in routes(visible):
        tool = visible.tools[name]
        if not tool.input_validator().is_valid(arguments):
            continue
        packet = response_value(await invoke_registered(get_runtime, name, arguments))
        data = packet.get("data") or {}
        check = data.get("window_check") or {"state": "unresolved"}
        checks.append(dict(entry=name, **check))
        actions = packet.get("provenance", {}).get("next_actions", [])
        if (
            packet.get("status") == "ok"
            and check["state"] == "complete"
            and len(actions) == len(arguments["business_goals"])
            and all(a["tool"] in visible.published for a in actions)
        ):
            plans.append((name, actions))
    data = dict(request=arguments, checks=checks, live_data_verified=False)
    ambiguous = len(plans) > 1 or any(c["state"] == "ambiguous" for c in checks)
    if len(plans) == 1 and not ambiguous:
        entry, actions = plans[0]
        return result(
            "ok",
            dict(data, selected_entry=entry, state="ready"),
            provenance=dict(
                next_actions=actions,
                data_environment="private_offline_replay",
                source_accessed=False,
                source_requests=0,
            ),
        )
    reason = "ambiguous_source" if ambiguous else "no_complete_window"
    explanation = (
        "多个授权来源均覆盖原窗口，不能按顺序代选。"
        if ambiguous
        else "未找到完整覆盖全部分项的授权回放。检查各分项覆盖，不能补零或换日期。"
    )
    return result(
        "partial",
        dict(data, state=reason),
        gaps=[gap(reason, explanation)],
        provenance=dict(next_actions=[], source_accessed=False, source_requests=0),
    )
