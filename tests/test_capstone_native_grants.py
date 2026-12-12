"""Negative controls for isolated native grant diagnostics."""

import pytest

from scripts.check_capstone_native_grants import (
    EXECUTE,
    PREPARE,
    PROVIDER,
    provider_state,
    verify_denials,
)


def events():
    result = []
    for index, reason in enumerate(
        (None, "authorization_view_changed", "tool_not_authorized", None)
    ):
        chain = []
        for level, stage in enumerate(
            (None,) if reason else (None, "tool.execute", "upstream.mcp")
        ):
            span = dict(
                tool=EXECUTE,
                request_id=str(index),
                span_id=f"{index}-{level}",
                stage=stage,
            )
            if level:
                span["parent_span_id"] = chain[-1]["span_id"]
            chain.append(span)
            result.append(dict(span, event="started"))
        for span in reversed(chain):
            result.append(
                dict(
                    span,
                    event="finished",
                    status="failed" if reason else "ok",
                    error_code=reason,
                )
            )
    return result


def test_only_expected_denials_and_complete_execution_paths_are_accepted():
    assert verify_denials(events()) == dict(
        execution_requests=4, matched_events=16, denials_without_dispatch=2
    )


@pytest.mark.parametrize(
    ("index", "change"),
    [
        (7, dict(error_code=None)),
        (7, dict(status="ok")),
        (9, dict(stage="upstream.mcp")),
        (9, dict(error_code="invalid_request")),
        (9, dict(request_id="1")),
        (2, dict(parent_span_id="foreign")),
        (3, dict(span_id="foreign")),
        (5, dict(event="started")),
    ],
)
def test_denial_must_not_be_a_dispatch_or_an_unrelated_failure(index, change):
    rows = events()
    rows[index].update(change)
    with pytest.raises(AssertionError):
        verify_denials(rows)


def snapshot(online):
    tools = [EXECUTE, PREPARE] if online else []
    group = dict(
        id=PROVIDER + "__structured_query",
        enabled=True,
        metadata=dict(provider_id=PROVIDER),
        provider_enabled=online,
        published_tools=tools.copy(),
    )
    return dict(toolsets=[group], published_tools=tools + ["other__read"])


def test_only_provider_publication_changes():
    selected, tools = provider_state(snapshot(True), True)
    assert tools == {EXECUTE, PREPARE}
    assert provider_state(snapshot(False), False) == (selected, set())


@pytest.mark.parametrize(
    "change",
    [
        dict(enabled=False),
        dict(provider_enabled=True),
        dict(published_tools=[EXECUTE]),
        dict(metadata=dict(provider_id="other")),
    ],
)
def test_offline_requires_preserved_selection_and_no_publication(change):
    state = snapshot(False)
    state["toolsets"][0].update(change)
    with pytest.raises(AssertionError):
        provider_state(state, False)


def test_offline_and_revoked_have_distinct_diagnostics():
    rows = events()
    with pytest.raises(AssertionError):
        verify_denials(rows, publication=True)
    rows[7]["error_code"] = "publication_changed"
    with pytest.raises(AssertionError):
        verify_denials(rows, publication=True)
    rows[9]["error_code"] = "tool_not_available"
    assert verify_denials(rows, publication=True)["denials_without_dispatch"] == 2
    with pytest.raises(AssertionError):
        verify_denials(rows)


@pytest.mark.parametrize("publication", [True, False])
def test_both_denials_must_finish_during_the_first_upstream_call(publication):
    rows = events()
    if publication:
        rows[7]["error_code"] = "publication_changed"
        rows[9]["error_code"] = "tool_not_available"
    shifted = rows[:3] + rows[6:10] + rows[3:6] + rows[10:]
    assert (
        verify_denials(shifted, publication=publication, inflight=True)[
            "denials_during_upstream_call"
        ]
        == 2
    )
    for wrong in (
        rows,
        rows[:3] + rows[6:8] + rows[3:6] + rows[8:],
        rows[:2] + rows[6:10] + rows[2:6] + rows[10:],
    ):
        with pytest.raises(AssertionError):
            verify_denials(wrong, publication=publication, inflight=True)


@pytest.mark.parametrize("publication", [False, True])
def test_queued_denial_checks_stage_reason_and_recovery_order(publication):
    rows = events()
    if publication:
        rows[7]["error_code"] = "publication_changed"
        rows[9]["error_code"] = "tool_not_available"
    reason = rows[7]["error_code"]
    queued = [dict(rows[i], request_id="waiting") for i in (0, 1, 4, 5)]
    for row in queued:
        row["span_id"] = "q-" + row["span_id"]
        if row.get("parent_span_id"):
            row["parent_span_id"] = "q-" + row["parent_span_id"]
        if row["event"] == "finished":
            row.update(status="error", error_code=reason)
    before = rows[:3] + queued[:2] + rows[6:10]
    current = before + rows[3:6] + queued[2:] + rows[10:]

    def verify(stream):
        return verify_denials(stream, publication=publication, inflight=True, queued=True)

    assert verify(current)["queued_rejection"] == reason
    for invalid in (
        before + queued[2:] + rows[3:6] + rows[10:],
        before + rows[3:6] + rows[10:] + queued[2:],
    ):
        with pytest.raises(AssertionError):
            verify(invalid)
    for change in (
        dict(stage="upstream.mcp"),
        dict(status="ok"),
        dict(error_code="unknown"),
        dict(span_id="unrelated"),
    ):
        invalid = current.copy()
        invalid[12] = dict(invalid[12], **change)
        with pytest.raises(AssertionError):
            verify(invalid)
