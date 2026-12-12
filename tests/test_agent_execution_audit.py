import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from scripts.agent_execution_audit import ExecutionAudit


@pytest.fixture
def run():
    audit = ExecutionAudit(
        dict(task_id="t", run_id="r", trace_id="trace", parent_span_id="host")
    )
    events = []

    async def reply(name, args, catalog, *, diagnostics):
        root = dict(
            diagnostics,
            request_id="request",
            span_id="root",
            chain_scope="task_correlated",
            tool="query",
        )
        child = dict(root, parent_span_id="root", span_id="tool", stage="tool.execute")
        read = dict(child, parent_span_id="tool", span_id="read", stage="database.read")
        events.extend(
            [
                dict(root, event="started"),
                dict(child, event="started"),
                dict(read, event="started"),
                dict(read, event="finished", status="ok"),
                dict(child, event="finished", status="ok"),
                dict(
                    root,
                    event="finished",
                    status="error",
                    error_code="ambiguous_data_source",
                ),
            ]
        )
        return {
            "structuredContent": dict(
                provenance=child,
                status="error",
                gaps=[dict(reason="ambiguous_data_source")],
            )
        }

    client = AsyncMock()
    client.call.side_effect = reply
    asyncio.run(audit.call(client, "query", {"source": "private", "limit": 5}, {}))
    return audit, client, events


def test_correlates_rotated_log_and_uses_root_business_status(run, tmp_path):
    audit, _, events = run
    path = tmp_path / "calls.jsonl"
    for file, rows in [(tmp_path / "calls.jsonl.1", events[:3]), (path, events[3:])]:
        file.write_text("".join(json.dumps(row) + "\n" for row in rows))
    report = audit.verify_file(path)
    assert report == dict(
        matched_calls=1,
        root_events=2,
        execution_events=2,
        read_spans_by_call=[1],
        repeated_tool_arguments=0,
        unexpected_calls=0,
    )


@pytest.mark.parametrize(
    "index,field",
    [
        (0, "task_id"),
        (0, "run_id"),
        (0, "trace_id"),
        (0, "parent_span_id"),
        (1, "parent_span_id"),
        (1, "client_call_id"),
        (1, "tool"),
        (1, "request_id"),
        (2, "client_call_id"),
        (3, "stage"),
        (3, "parent_span_id"),
        (3, "request_id"),
        (4, "span_id"),
        (5, "status"),
        (5, "error_code"),
        (5, "event"),
    ],
)
def test_reject_mismatch(run, index, field):
    audit, _, events = run
    events[index][field] = "changed"
    with pytest.raises(ValueError):
        audit.verify(events)


@pytest.mark.parametrize("index", range(6))
def test_reject_missing_or_duplicate_event(run, index):
    audit, _, events = run
    with pytest.raises(ValueError):
        audit.verify(events[:index] + events[index + 1 :])
    with pytest.raises(ValueError):
        audit.verify(events[: index + 1] + events[index:])


def test_repeated_arguments_stop_before_transport(run):
    audit, client, _ = run
    with pytest.raises(ValueError, match="repeated tool arguments"):
        asyncio.run(audit.call(client, "query", {"limit": 5, "source": "private"}, {}))
    assert client.call.await_count == 1
    with pytest.raises(ValueError, match="reused request_id"):
        asyncio.run(audit.call(client, "query", {"limit": 5, "source": "other"}, {}))
    assert client.call.await_count == 2
