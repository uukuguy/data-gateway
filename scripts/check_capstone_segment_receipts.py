"""Trace adjacent synthetic series windows through Capstone's durable call journal."""

import argparse
import asyncio
from contextlib import closing
import json
from pathlib import Path
from secrets import token_hex
import sqlite3
from tempfile import TemporaryDirectory

import pytest

from data_gateway.http_middleware import BearerMiddleware
from data_gateway.server import create_server
from scripts.check_capstone_coverage_grants import PROVIDER, invoke, tool_key
from scripts.capstone_segment_recovery import change_readings, recover
from scripts.check_capstone_months import serve
from scripts.check_capstone_native_grants import write_grants
from scripts.check_capstone_observations import fixture, discover_metric

TOOL = "query_object_series"
OWNER = dict(workspace_id="fixture", investigation_id="segments")
SESSION = dict(workspace="fixture", thread_id="thread", attempt_id="attempt")
EDGES = [f"2025-02-01T0{hour}:00:00+08:00" for hour in (0, 2, 4)]


def arguments(ref, index):
    return dict(
        metric_ref=ref,
        source_id="a",
        start_time=EDGES[index],
        end_time=EDGES[index + 1],
        resolution="day",
        statistics=["count", "above_count", "above_days"],
        threshold=1,
        cache_mode="bypass",
    )


def verify_business(response, index):
    packet = response["structuredContent"]
    assert not response.get("isError")
    assert packet["status"] == ("ok" if index else "partial")
    (entry,) = packet["data"]
    assert (
        entry["query"]["start_time"] == EDGES[index]
        and entry["query"]["end_time"] == EDGES[index + 1]
    )
    child = entry["result"]
    assert child["provenance"]["source_id"] == "a"
    assert child["data"]["summary"] == dict(
        count=index + 1, above_count=index + 1, above_days=1
    )
    return packet["status"]


def verify_trace(receipt, records, status):
    assert receipt["state"] == "observed" and receipt["observed_status"] == status
    assert receipt["phase_read_status"] == "retained" and not receipt["truncated"]
    assert receipt["automatic_retry"] is False
    assert not {"data", "arguments", "result", "points"} & receipt.keys()
    stages = [p["stage"] for p in receipt["phases"]]
    assert {"tool.execute", "database.read", "statistics.aggregate"} <= set(stages)
    assert [r["stage"] for r in records if r["event"] == "started"] == [
        "gateway.call",
        *stages,
    ]
    stack = []
    for r in records:
        if r["event"] == "started":
            stack.append(r["stage"])
        else:
            assert r["event"] == "finished" and stack and stack.pop() == r["stage"]
    assert not stack and records[-1]["stage"] == "gateway.call"
    assert records[-1]["severity"] == ("warning" if status == "partial" else "info")
    refs = {r["record_ref"] for r in records}
    assert len(refs) == len(records)
    return refs


async def read_trace(access, scope, receipt, status):
    records = []
    query = dict(request_id=receipt["request_id"], limit=12)
    cursors = []
    while True:
        page = await access.read_logs(scope, query)
        assert page["log_read_status"] == "retained" and not page["truncated"]
        assert page["records"] and len(page["records"]) <= query["limit"]
        records.extend(page["records"])
        cursor = page["next_cursor"]
        if not cursor:
            break
        assert cursor not in cursors and len(records) <= 2 * (
            1 + len(receipt["phases"])
        )
        cursors.append(cursor)
        query["cursor"] = cursor
    assert cursors
    by_client = await access.read_logs(
        scope, dict(client_call_id=receipt["client_call_id"], limit=50)
    )
    assert by_client["next_cursor"] is None and by_client["records"] == records
    return verify_trace(receipt, records, status), cursors[0]


async def discard_response(client, access, send, args, label, *, read_unavailable):
    """Inject loss after a real response. Only the test observer sees that response."""
    original = client._progressive_call
    observed = []

    async def loss(*a, **kw):
        packet = await original(*a, **kw)
        observed.append(
            packet.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        raise OSError("simulated loss at client transport boundary")

    reads = []
    invoke_original = access.invoke

    async def intercept(operation, document):
        assert operation == "read" and document["client_call_id"] == label
        reads.append(operation)
        if read_unavailable:
            raise TimeoutError("synthetic receipt timeout")
        return await invoke_original(operation, document)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(client, "_progressive_call", loss)
        patch.setattr(access, "invoke", intercept)
        result = await send(args, label)
    (packet,) = observed
    assert reads == ["read"]
    if read_unavailable:
        assert result == dict(
            result_state="unknown",
            receipt_status="unavailable",
            client_call_id=label,
            automatic_retry=False,
        )
    else:
        assert set(result) == {"receipt"}
        receipt = result["receipt"]
        assert receipt["observed_status"] == packet["structuredContent"]["status"]
        assert (
            receipt["request_id"]
            == packet["structuredContent"]["provenance"]["request_id"]
        )
        assert receipt["automatic_retry"] is False and "data" not in receipt
    return packet


async def exercise(root, adapter, gateway, patch, db):
    from capstone_agent.gateway_diagnostics import (
        attempt_diagnostics,
        response_diagnostics,
    )
    from capstone_agent.gateway_investigation import SessionCallJournal

    server = create_server(gateway)
    token, peer = token_hex(24), token_hex(24)
    write_grants(
        root,
        {
            tok: dict(providers=[PROVIDER], investigation_subject=name)
            for tok, name in [(token, "reader"), (peer, "peer")]
        },
    )
    runtime = server.toolset_runtime
    original = runtime.call
    dispatched = []

    async def record(name, *args, **kwargs):
        if name == TOOL:
            dispatched.append(name)
        return await original(name, *args, **kwargs)

    patch.setattr(runtime, "call", record)
    app = BearerMiddleware(server.streamable_http_app(), token_hex(24))
    async with serve(root, app, adapter) as make:
        client = make("reader.json", token)
        catalog = await client.prepare()
        ref = await discover_metric(
            lambda tool, **args: invoke(client, catalog, tool, **args)
        )
        key = tool_key(catalog, TOOL)
        instance = catalog["instance"]["instance_id"]
        owner = dict(**OWNER, instance_id=instance, idempotency_key="bind")
        path = root / "journal.sqlite"
        journal = SessionCallJournal(path)
        expected = {}
        async with client.investigation_access() as access:
            bound = await access.invoke("bind", owner)
            scope = dict(**OWNER, binding_handle=bound["binding_handle"])

            async def send(args, label):
                return await access.call_registered(
                    client,
                    key,
                    args,
                    catalog,
                    scope=scope,
                    diagnostics=dict(
                        attempt_diagnostics(SESSION["attempt_id"]), client_call_id=label
                    ),
                )

            for operation, index in [("left", 0), ("right", 1), ("recheck", 0)]:
                args = arguments(ref, index)
                label, created = journal.reserve(
                    **SESSION,
                    operation=operation,
                    binding=scope,
                    tool=key,
                    arguments=args,
                    client_call_id=token_hex(12),
                )
                assert created
                if operation == "recheck":
                    response = (await send(args, label))["business_response"]
                    (old_left,) = response["structuredContent"]["data"]
                else:
                    response = await discard_response(
                        client,
                        access,
                        send,
                        args,
                        label,
                        read_unavailable=operation == "right",
                    )
                status = verify_business(response, index)
                request = response_diagnostics(response)["request_id"]
                expected[operation] = (index, label, request, status)
            assert len({item[2] for item in expected.values()}) == 3
            baseline = await access.invoke(
                "read", dict(**scope, client_call_id=expected["recheck"][1])
            )
            change_readings(db, root / "source.sqlite")
            left = expected["left"]
            retry = await send(arguments(ref, 0), left[1])
            assert (
                set(retry) == {"receipt"} and retry["receipt"]["request_id"] == left[2]
            )
            conflict = await send(arguments(ref, 1), left[1])
            assert (
                conflict["business_response"]["structuredContent"]["error"]["code"]
                == "call_conflict"
            )
        reader = make("reopened.json", token)
        reopened = SessionCallJournal(path)
        async with reader.investigation_access() as access:
            assert (await access.invoke("bind", owner))["binding_handle"] == scope[
                "binding_handle"
            ]
            with pytest.raises(
                adapter.GatewayError, match="^investigation_request_invalid$"
            ):
                reopened.lookup(
                    **SESSION, operation="left", tool=key, arguments=arguments(ref, 1)
                )
            refs = set()
            cursor = None
            page = await access.invoke("list", dict(**scope, limit=2))
            following = await access.invoke(
                "list", dict(**scope, limit=2, cursor=page["next_cursor"])
            )
            assert page["next_cursor"] and not following["next_cursor"]
            listed = page["receipts"] + following["receipts"]
            assert [r["client_call_id"] for r in listed] == [
                row[1] for row in expected.values()
            ]
            for summary, (operation, (index, label, request, status)) in zip(
                listed, expected.items(), strict=True
            ):
                saved_scope, saved_label = reopened.lookup(
                    **SESSION,
                    operation=operation,
                    tool=key,
                    arguments=arguments(ref, index),
                )
                assert (saved_scope, saved_label) == (scope, label)
                first = await access.invoke(
                    "read", dict(**saved_scope, client_call_id=saved_label)
                )
                assert first == await access.invoke(
                    "read", dict(**saved_scope, request_id=first["request_id"])
                )
                for field in (
                    "client_call_id",
                    "request_id",
                    "instance_id",
                    "tool",
                    "observed_status",
                    "tool_contract_revision",
                    "state",
                    "automatic_retry",
                ):
                    assert first[field] == summary[field]
                assert first["tool"] == TOOL and first["instance_id"] == instance
                assert (
                    first["tool_contract_revision"]
                    == catalog["tools"][key]["progressive"]["tool_contract_revision"]
                )
                assert (
                    first["client_call_id"] == label and first["request_id"] == request
                )
                if cursor:
                    with pytest.raises(
                        adapter.GatewayError, match="^receipt_not_visible$"
                    ):
                        await access.read_logs(
                            scope, dict(request_id=request, cursor=cursor)
                        )
                current, cursor = await read_trace(access, scope, first, status)
                assert current.isdisjoint(refs)
                refs.update(current)
            assert dispatched == [TOOL] * 3
            refreshed = await reader.prepare()
            assert tool_key(refreshed, TOOL) == key
            requests = {row[2] for row in expected.values()}

            async def submit(operation, args):
                label, created = reopened.reserve(
                    **SESSION,
                    operation=operation,
                    binding=scope,
                    tool=key,
                    arguments=args,
                    client_call_id=token_hex(12),
                )
                assert created
                reply = await access.call_registered(
                    reader,
                    key,
                    args,
                    refreshed,
                    scope=scope,
                    diagnostics=dict(
                        attempt_diagnostics(SESSION["attempt_id"]), client_call_id=label
                    ),
                )
                response = reply["business_response"]
                packet = response["structuredContent"]
                receipt = await access.invoke(
                    "read", dict(**scope, client_call_id=label)
                )
                request = response_diagnostics(response)["request_id"]
                assert request not in requests and receipt["request_id"] == request
                requests.add(request)
                assert (
                    receipt["state"] == "observed"
                    and receipt["observed_status"] == packet["status"]
                )
                assert (
                    receipt["phase_read_status"] == "retained"
                    and not receipt["truncated"]
                )
                return packet, receipt

            recovery = await recover(
                db,
                [arguments(ref, i) for i in (0, 1)],
                old_left,
                lambda tool, **args: invoke(reader, refreshed, tool, **args),
                submit,
            )
            all_receipts = await access.invoke("list", dict(**scope, limit=10))
            assert not all_receipts["next_cursor"] and len(
                all_receipts["receipts"]
            ) == len(requests)
            assert {r["request_id"] for r in all_receipts["receipts"]} == requests
            assert baseline == await access.invoke(
                "read", dict(**scope, request_id=baseline["request_id"])
            )
            for original_receipt in listed:
                saved = await access.invoke(
                    "read",
                    dict(**scope, client_call_id=original_receipt["client_call_id"]),
                )
                assert (
                    saved["request_id"] == original_receipt["request_id"]
                    and saved["observed_status"] == original_receipt["observed_status"]
                )
        other = make("peer.json", peer)
        async with other.investigation_access() as access:
            different = await access.invoke("bind", owner)
            assert different["binding_handle"] != scope["binding_handle"]
            peer_scope = dict(**OWNER, binding_handle=different["binding_handle"])
            for probe in (scope, peer_scope):
                for query in (dict(client_call_id=left[1]), dict(request_id=left[2])):
                    with pytest.raises(
                        adapter.GatewayError, match="^receipt_not_visible$"
                    ):
                        await access.invoke("read", dict(**probe, **query))
                    with pytest.raises(
                        adapter.GatewayError, match="^receipt_not_visible$"
                    ):
                        await access.read_logs(probe, query)
        assert dispatched == [TOOL] * 8
        return dict(
            scope="synthetic_local_sqlite",
            model_called=False,
            dispatched=len(dispatched),
            registered_calls=len(all_receipts["receipts"]),
            original_receipt_unchanged=True,
            revision_recovery=recovery,
            verified_log_records=len(refs),
            window_statuses=[row[3] for row in expected.values()],
            client_journal_reopened=True,
            client_response_losses=2,
            partial_receipt_recovered_immediately=True,
            unknown_until_reconnected=True,
            duplicate_reused_receipt=True,
            changed_window_rejected=True,
            distinct_recheck_verified=True,
            cross_request_log_cursor_rejected=True,
            peer_receipts_hidden=True,
            business_body_recovered=False,
        )


async def run(capstone_root):
    source = (capstone_root / "packages/capstone-agent/src").resolve()
    with TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(source))
        from capstone_agent import data_gateway_mcp

        assert Path(data_gateway_mcp.__file__).resolve().is_relative_to(source)
        root = Path(folder)
        patch.setenv("DATA_GATEWAY_ACCESS_FILE", str(root / "access.json"))
        patch.setenv("DATA_GATEWAY_STATE_DIR", str(root / "state"))
        patch.setenv("DATA_GATEWAY_DIAGNOSTICS_PATH", str(root / "calls.jsonl"))
        gateway = fixture(root)
        with closing(sqlite3.connect(root / "source.sqlite")) as db, db:
            db.executemany(
                "INSERT INTO H_2025 VALUES('01','P','a',?,?)",
                [(f"2025-02-01 0{i}:00:00", i + 1) for i in range(1, 4)],
            )
        with closing(sqlite3.connect(root / "source.sqlite")) as writer:
            assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
            writer.execute("PRAGMA wal_autocheckpoint=0")
            return await exercise(root, data_gateway_mcp, gateway, patch, writer)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--capstone-root", type=Path, default=Path("../capstone"))
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable assertions for acceptance")
    print(json.dumps(asyncio.run(run(args.capstone_root)), indent=2))
