"""Finite decisions for national discovery. See tools/gateway_verification/Navigation.lean."""

from data_gateway.navigation import SCHEMA, project_navigation
from .data_atlas import SCOPE_TAGS, extract_metric_facets


def scope_allowed(requested: bool, matches: bool, unknown: bool, strict: bool) -> bool:
    """Untagged legacy names may be looked up, never upgraded to verified scope."""
    return not requested or (not strict if unknown else matches)


def scoped_default(active: bool, unique: bool, exact: bool, matches: bool) -> bool:
    """Only an unambiguous full registration can stand in for a cold catalog."""
    return not active and unique and exact and matches


def metric_step(complete: bool, requires_choice: bool, eligible_source: bool) -> str:
    if not complete:
        return "blocked"
    if requires_choice:
        return "needs_data_source_selection"
    if eligible_source:
        return "ready_for_measurement_prepare"
    return "ready_for_binding_lookup"


def disposition(blocked: bool, needs_choice: bool, partial: bool, has_actions: bool) -> str:
    """An action is a proposal. Only the consumer can authorize its execution."""
    if blocked:
        return "stop"
    if has_actions:
        return "review" if needs_choice or partial else "ready"
    if needs_choice:
        return "clarify"
    return "stop" if partial else "done"


def check_scope(row, requested, strict):
    """Reject before consulting history. Never use historical rank as a scope match."""
    if not row.get("metric"):
        return
    metric_id = row["metric"].get("MEAS_ID")
    if type(metric_id) not in (str, int) or not str(metric_id).strip():
        del row["metric"]
        row["state"] = "metric_definition_unresolved"
        row["missing_inputs"].append("unique_applicable_metric")
        return
    tag = extract_metric_facets(row["metric"], {})["scope_tag"]
    if scope_allowed(bool(requested), tag == SCOPE_TAGS.get(requested), tag == "unspecified", strict):
        return
    del row["metric"]
    row["state"] = "needs_metric_disambiguation"
    row["missing_inputs"].append("matching_business_scope")


def source_allowed(unique, verified, fresh, stable, compatible, confirmed):
    return unique and verified and fresh and stable and compatible and confirmed


def source_choice(point, preferred):
    """A ranked ID outside the eligible set cannot be executed or recommended."""
    candidates = point.get("candidates", [])
    winner = point.get("recommended_option_id")
    if not winner and not preferred and len(candidates) == 1:
        winner = candidates[0].get("data_source_id")
    matching = [row for row in candidates if row.get("data_source_id") == winner]
    entry = matching[0] if len(matching) == 1 else {}
    if not source_allowed(
        isinstance(winner, str) and bool(winner.strip()) and len(matching) == 1,
        entry.get("status") == "verified_non_empty",
        entry.get("verification_fresh") is True,
        entry.get("catalog_changed") is False,
        preferred is None or preferred == winner,
        point.get("user_confirmation_recommended") is False,
    ):
        return None
    return winner


CHOICE_STATES = frozenset({
    "needs_metric_disambiguation", "needs_object_disambiguation", "needs_data_source_selection",
    "needs_business_scope", "needs_component_selection", "needs_confirmation",
})


def navigation_receipt(data, actions, *, protected=False):
    """Use *published* actions after filtering. One blocked item need not stop a batch."""
    window = (data.get("window_check") or {}).get("state")
    window_closed = window in {"no_common_source", "incomplete"}
    rows = data.get("business_resolutions") or [data.get("business_resolution") or {}]
    needs_choice = (
        window in {"ambiguous", "needs_clarification"}
        or any(row.get("state") in CHOICE_STATES for row in rows)
        or any(item.get("user_confirmation_recommended") is not False
               or item.get("ranking_basis") in ("historical_habit", "province_prefix_preference")
               and item.get("total_candidates", len(item.get("candidates", []))) > 1
               for item in data.get("choice_points", []))
    )
    partial = bool(data.get("gaps") or any(row.get("missing_inputs") for row in rows))
    blocked = protected or window_closed
    if window == "ambiguous":
        actions = []
    decision = disposition(blocked, needs_choice, partial, bool(actions))
    # This policy never grants access and only restricts repeats within the same attempt.
    return {
        "schema": SCHEMA,
        "decision": decision,
        "repeat_same_input": False,
        "requires_choice": needs_choice,
        "action_count": 0 if blocked else len(actions),
    }


def finalize_navigation(data, provenance, *, protected=False, available=None):
    """Only published proposals may appear in nested navigation previews."""
    actions = provenance["next_actions"]
    receipt = navigation_receipt(data, actions, protected=protected)
    provenance["navigation"] = receipt
    if not receipt["action_count"]:
        provenance["next_actions"] = []
    project_navigation(data, provenance, [(a, a) for a in provenance["next_actions"]
                                          if available is None or a.get("tool") in available])
