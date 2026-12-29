"""Restrict gateway-navigation/1 proposals at the final publication boundary.

The provider owns business interpretation. A publisher may rename, filter or
reject a proposal. It may never promote a partial selection to a unique route.
"""
import json

SCHEMA = "gateway-navigation/1"


def publication_step(remaining: bool, filtered: bool, review: bool, choice: bool) -> str:
    """Refine an existing ready/review receipt, never create a new action."""
    if not remaining:
        return "stop"
    return "review" if filtered or review or choice else "ready"


def _identity(action):
    if not isinstance(action, dict) or not isinstance(action.get("arguments"), dict):
        return None
    name = action.get("tool")
    if not isinstance(name, str) or not name.strip():
        return None
    return name, json.dumps(action["arguments"], sort_keys=True, allow_nan=False, separators=(",", ":"))


def project_navigation(data, provenance, accepted):
    """Use exact (tool, wire arguments) pairs at registered preview positions only."""
    nav = provenance["navigation"]
    original = provenance["next_actions"]
    decision = nav.get("decision")
    choice = nav.get("requires_choice")
    if (nav.get("schema") != SCHEMA or nav.get("repeat_same_input") is not False
            or type(nav.get("action_count")) is not int or nav["action_count"] != len(original)
            or type(choice) is not bool or decision not in {"stop", "done", "clarify", "ready", "review"}
            or bool(original) != (decision in {"ready", "review"})
            or (decision in {"ready", "done"} and choice) or (decision == "clarify" and not choice)):
        raise ValueError("Invalid provider navigation receipt")
    published = {}
    for source, target in accepted:
        key = _identity(source)
        if key is not None:
            published[key] = target
    if original:
        nav["decision"] = publication_step(bool(published), len(published) != len(original),
                                           decision == "review", choice)
    nav["action_count"] = len(published)
    provenance["next_actions"] = list(published.values())
    rows = [data.get("business_resolution"), data.get("batch_summary"),
            *(data.get("business_resolutions") or []), *(data.get("batch_results") or [])]
    for row in rows:
        if isinstance(row, dict) and "next_actions" in row:
            row["next_actions"] = [published[key] for item in row["next_actions"]
                                   if (key := _identity(item)) in published]
