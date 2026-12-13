import asyncio
from unittest.mock import AsyncMock

import pytest

from scripts.capstone_sqlite_evidence import EvidenceRevision
from scripts.check_capstone_services import (
    CATALOG,
    NativeCallAudit,
    business_check,
    check_origin,
    verify_routes,
)


@pytest.fixture
def route():
    context = dict(
        task_id="task", run_id="run", trace_id="trace", parent_span_id="host"
    )
    root = dict(
        context,
        client_call_id="call",
        request_id="request",
        span_id="root",
        tool="renamed_entry",
        chain_scope="task_correlated",
    )
    tool = dict(root, stage="tool.execute", parent_span_id="root", span_id="tool")
    native = dict(tool, stage="upstream.mcp", parent_span_id="tool", span_id="native")
    failure = dict(event="finished", status="error", error_code="invalid_request")
    events = [dict(item, event="started") for item in [root, tool, native]]
    events.extend(
        [
            dict(
                native, event="finished", status="ok", native_tool="get_business_object"
            ),
            dict(tool, provider_id=CATALOG, **failure),
            dict(root, **failure),
        ]
    )
    return (
        events,
        context,
        [("call", CATALOG, "renamed_entry", "get_business_object", "invalid_request")],
    )


def test_transport_success_with_business_refusal(route):
    assert verify_routes(*route) == dict(
        matched_calls=1, matched_events=6, business_rejections=1
    )


@pytest.mark.parametrize(
    "index,key",
    [
        (0, "client_call_id"),
        (1, "tool"),
        (2, "tool"),
        (2, "parent_span_id"),
        (3, "native_tool"),
        (3, "request_id"),
        (4, "provider_id"),
        (4, "status"),
        (5, "error_code"),
    ],
)
def test_wrong_route_or_missing_rejection_is_not_evidence(route, index, key):
    route[0][index][key] = "wrong"
    with pytest.raises(ValueError):
        verify_routes(*route)


@pytest.mark.parametrize("change", ["provider", "alias"])
def test_unreviewed_route_is_rejected_before_dispatch(change):
    pytest.importorskip("capstone_agent.gateway_diagnostics")
    dispatch = AsyncMock()
    audit = NativeCallAudit(dispatch, {(CATALOG, "entry"): "get_business_object"})
    item = dict(
        name="entry" if change == "provider" else "different",
        progressive=dict(provider_id=CATALOG if change == "alias" else "other"),
    )
    with pytest.raises(ValueError, match="Unreviewed native binding"):
        asyncio.run(audit.call("key", {}, {"tools": {"key": item}}))
    dispatch.assert_not_called()


@pytest.mark.parametrize(
    "status, reason", [("error", None), ("ok", "invalid_request"), ("unknown", None)]
)
def test_unconfirmed_business_outcome_cannot_supply_receipt(status, reason):
    pytest.importorskip("capstone_agent.gateway_diagnostics")
    dispatch = AsyncMock(
        return_value={
            "structuredContent": {"status": status, "error": {"reason": reason}}
        }
    )
    audit = NativeCallAudit(dispatch, {(CATALOG, "entry"): "get_business_object"})
    item = dict(name="entry", progressive=dict(provider_id=CATALOG))
    with pytest.raises(ValueError, match="business outcome"):
        asyncio.run(audit.call("key", {}, {"tools": {"key": item}}))
    assert not audit.calls


def test_distinct_requests_cannot_reuse_client_call_identity(route):
    events, context, calls = route
    replacements = {
        "request": "second",
        "root": "root2",
        "tool": "tool2",
        "native": "native2",
    }
    duplicate = [
        {key: replacements.get(value, value) for key, value in row.items()}
        for row in events
    ]
    with pytest.raises(ValueError, match="client call identity"):
        verify_routes(events + duplicate, context, calls + calls)


@pytest.fixture
def overlapping(route):
    events, context, calls = route
    # The second invocation finishes before the first. Both use the same alias.
    second = [
        dict(
            row,
            client_call_id="fast",
            request_id="second",
            span_id="fast-" + row["span_id"],
            parent_span_id="fast-" + row["parent_span_id"]
            if row.get("stage")
            else "host",
        )
        for row in events
    ]
    receipts = [("fast", *calls[0][1:]), *calls]
    return events[:3] + second + events[3:], context, receipts


def test_overlapping_calls_keep_sequential_dependencies(overlapping):
    rows, context, calls = overlapping
    report = verify_routes(
        rows, context, calls, completed_before={"call": 0, "fast": 0}
    )
    assert report == dict(matched_calls=2, matched_events=12, business_rejections=2)
    with pytest.raises(ValueError, match="call order"):
        verify_routes(rows, context, calls)
    with pytest.raises(ValueError, match="call order"):
        verify_routes(rows, context, calls, completed_before={"call": 1, "fast": 0})
    with pytest.raises(ValueError, match="unfinished"):
        verify_routes(
            rows, context, calls, completed_before={"call": 0, "fast": 0, "pending": 1}
        )


@pytest.mark.parametrize(
    "field", ["request_id", "span_id", "parent_span_id", "client_call_id"]
)
def test_interleaved_upstream_events_cannot_be_swapped(overlapping, field):
    rows, context, calls = overlapping
    rows[6][field], rows[9][field] = rows[9][field], rows[6][field]
    with pytest.raises(ValueError):
        verify_routes(rows, context, calls, completed_before={"call": 0, "fast": 0})


def test_unexpected_retry_is_not_evidence(route):
    events, context, calls = route
    with pytest.raises(ValueError):
        verify_routes(events + events, context, calls)


@pytest.mark.parametrize(
    "field",
    [
        "source_instance",
        "service_instance",
        "data_environment",
        "driver",
        "transaction_snapshot_verified",
    ],
)
def test_require_same_copy_and_separate_service_identity(field):
    p = dict(
        source_instance="copy",
        data_environment="historical_copy",
        service_instance="catalog",
        driver="sqlite",
        transaction_snapshot_verified=False,
    )
    check_origin({"provenance": p}, "copy", "catalog", environment="historical_copy")
    with pytest.raises(ValueError):
        check_origin(
            {"provenance": dict(p, **{field: "changed"})},
            "copy",
            "catalog",
            environment="historical_copy",
        )


@pytest.mark.parametrize("change", ["source", "ambiguous", "incomplete"])
def test_unresolved_object_stops_before_query(change):
    ref = dict(
        source_instance="other" if change == "source" else "copy",
        object_type="grid",
        object_id="g",
    )
    call = AsyncMock(
        return_value=dict(
            next_offset=1 if change == "incomplete" else None,
            auto_selected=False,
            objects=[dict(object_ref=ref)] * (2 if change == "ambiguous" else 1),
        )
    )
    with pytest.raises((AssertionError, ValueError)):
        asyncio.run(business_check(call, "copy", "g", "fixture"))
    call.assert_awaited_once_with(
        CATALOG, "find_business_objects", object_type="grid", name="fixture"
    )


@pytest.mark.parametrize(
    "invalid", [None, 1, [], "", "sqlite-v1:abc", "sqlite-v2:" + "a" * 64]
)
def test_source_revision_must_be_comparable(invalid):
    pin = EvidenceRevision()
    with pytest.raises(ValueError, match="missing or unsupported"):
        pin.observe({"source_revision": invalid})


def test_revision_change_invalidates_the_entire_run_even_if_totals_match():
    pin = EvidenceRevision()
    first = dict(source_revision="sqlite-v1:" + "a" * 64, query_ref="detail")
    summary = dict(first, query_ref="summary", rows=[{"total": 23}])
    assert pin.guard() == {}
    pin.observe(first)
    assert pin.guard() == {"expected_source_revision": first["source_revision"]}
    pin.observe(summary)
    with pytest.raises(ValueError, match="revision changed"):
        pin.observe(dict(summary, source_revision="sqlite-v1:" + "b" * 64))
    with pytest.raises(ValueError, match="restart"):
        pin.observe(first)
    with pytest.raises(ValueError, match="restart"):
        pin.guard()
    EvidenceRevision().observe(first)


def test_plant_index_guard_excludes_overlapping_refreshes_and_releases_on_error(
    tmp_path,
):
    from scripts.check_capstone_services import plant_index_guard

    with pytest.raises(ValueError, match="aborted"):
        with plant_index_guard(tmp_path):
            with pytest.raises(RuntimeError, match="already running"):
                with plant_index_guard(tmp_path):
                    pytest.fail("second refresh entered the same workspace")
            raise ValueError("aborted")
    with plant_index_guard(tmp_path):
        pass
