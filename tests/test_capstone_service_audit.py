import asyncio
from unittest.mock import AsyncMock

import pytest

from scripts.check_capstone_services import (
    CATALOG,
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
        tool="epri-catalog__get_business_object",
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
        [("call", CATALOG, "get_business_object", "invalid_request")],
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


def test_unexpected_retry_is_not_evidence(route):
    events, context, calls = route
    with pytest.raises(ValueError):
        verify_routes(events + events, context, calls)


@pytest.mark.parametrize(
    "field",
    ["source_instance", "service_instance", "driver", "transaction_snapshot_verified"],
)
def test_require_same_copy_and_separate_service_identity(field):
    p = dict(
        source_instance="copy",
        service_instance="catalog",
        driver="sqlite",
        transaction_snapshot_verified=False,
    )
    check_origin({"provenance": p}, "copy", "catalog")
    with pytest.raises(ValueError):
        check_origin({"provenance": dict(p, **{field: "changed"})}, "copy", "catalog")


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
