"""Negative controls for isolated native grant diagnostics."""

import pytest

from scripts.check_capstone_native_grants import EXECUTE, verify_denials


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
