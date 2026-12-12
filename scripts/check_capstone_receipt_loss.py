"""Lose a successful synthetic response on either side of the gateway."""

import asyncio
import json
from unittest.mock import patch

import httpx
from mcp import ClientSession
import pytest

from scripts.check_capstone_native_grants import (
    PROVIDER,
    first_query,
    run,
    wait_for_queue,
    write_grants,
)
from scripts.check_capstone_shared_session import (
    bind,
    connection,
    control,
    execute,
    prepare,
)


async def duplicate(http, scope, args, label, receipt):
    repeated = await execute(http, scope, args, label)
    assert repeated["isError"]
    body = repeated["structuredContent"]
    assert body["error"]["code"] == "call_already_registered"
    for field in (
        "request_id",
        "state",
        "client_call_id",
        "observed_status",
        "error_code",
        "automatic_retry",
    ):
        assert body["receipt"][field] == receipt[field]


async def exercise(root, token, client, path, gate, reads):
    write_grants(
        root, {token: dict(providers=[PROVIDER], investigation_subject="reader")}
    )
    view = await client.prepare()
    args = await prepare(client, view, "s1")
    lost = []

    async def discard(response):
        await response.aread()
        assert response.json()["result"]["structuredContent"]["data"]["rows"] == [
            {"t.ID": "s1"}
        ]
        lost.append("client")
        raise httpx.ReadError("synthetic response loss", request=response.request)

    async with (
        connection(root, token) as http,
        connection(root, token, event_hooks={"response": [discard]}) as lossy,
    ):
        scope = await bind(http)

        async def read(label):
            item = await control(http, "read", dict(**scope, client_call_id=label))
            assert (
                item["client_call_id"] == label
                and item["request_id"]
                and item["automatic_retry"] is False
            )
            return item

        async def request():
            with pytest.raises(httpx.ReadError, match="synthetic response loss"):
                await execute(lossy, scope, args, "queued")

        async with (
            asyncio.TaskGroup() as tasks,
            first_query(execute(http, scope, args, "leader"), gate) as leader,
        ):
            pending = tasks.create_task(request())
            await wait_for_queue(pending)
            before = await read("queued")
            assert before["state"] == "unknown" and before["observed_status"] is None
            assert before["error_code"] is None
            assert [p["stage"] for p in before["phases"]] == ["tool.execute"]
            await duplicate(http, scope, args, "queued", before)
            assert not leader.done() and not pending.done() and len(reads) == 1
            gate.release.set()
        assert lost == ["client"] and len(reads) == 2
        recovered = await read("queued")
        assert recovered["request_id"] == before["request_id"]
        assert recovered["state"] == "observed" and recovered["observed_status"] == "ok"
        assert [p["status"] for p in recovered["phases"]] == ["ok", "ok"]
        assert "data" not in recovered
        await duplicate(http, scope, args, "queued", recovered)
        original = ClientSession.call_tool

        async def lose_native(session, name, *pos, **kw):
            result = await original(session, name, *pos, **kw)
            if name == "execute_data_query":
                assert result.structuredContent["data"]["rows"] == [{"t.ID": "s1"}]
                lost.append("upstream")
                raise httpx.ReadError("synthetic native result loss")
            return result

        with patch.object(ClientSession, "call_tool", lose_native):
            reply = await execute(http, scope, args, "upstream")
        assert reply["isError"] and lost == ["client", "upstream"] and len(reads) == 3
        assert (reply.get("structuredContent") or {}).get("executed") is not False
        unknown = await read("upstream")
        assert unknown["state"] == "unknown" and unknown["observed_status"] is None
        assert unknown["error_code"] == "mcp_execution_unknown", unknown["error_code"]
        await duplicate(http, scope, args, "upstream", unknown)
        assert len(reads) == 3
        assert all(
            value not in json.dumps([unknown, recovered])
            for value in (
                "t.ID",
                "main.stations",
                args["expected_query_ref"],
                scope["binding_handle"],
            )
        )
        query = dict(**scope, client_call_id="upstream")
        evidence = await control(http, "evidence", query)
        assert evidence["observed_status"] == "unknown"
        logs = await control(http, "logs", query)
        assert any("执行结果未知" in row["message"] for row in logs["records"])
        assert "synthetic native result loss" not in json.dumps(logs)
        # The lost session was discarded. Fail discovery on the next connection
        # and its one reconnect, before the new request can reach tools/call.
        attempts = []

        async def fail_discovery(*pos, **kw):
            attempts.append(1)
            raise httpx.ConnectError("synthetic discovery failure")

        with patch.object(ClientSession, "list_tools", fail_discovery):
            blocked = await execute(http, scope, args, "discovery")
        assert blocked["isError"] and len(attempts) == 2
        failed = await read("discovery")
        assert failed["state"] == "observed" and failed["observed_status"] == "failed"
        assert failed["error_code"] == "mcp_connect_failed"
        assert [p["stage"] for p in failed["phases"]] == ["tool.execute"]
        await duplicate(http, scope, args, "discovery", failed)
        assert len(reads) == 3
        fresh = await execute(http, scope, await prepare(client, view, "s1"), "fresh")
        assert fresh["structuredContent"]["data"]["rows"] == [{"t.ID": "s1"}]
        assert len(reads) == 4

        # Lose a terminal business rejection, not a transport failure at the source.
        async def discard_rejection(response):
            await response.aread()
            packet = response.json()["result"]["structuredContent"]
            assert packet["status"] == "error" and packet["data"] == {}
            assert packet["error"]["reason"] == "data_environment_mismatch"
            assert packet["error"]["scope"]["source_accessed"] is False
            raise httpx.ReadError("synthetic rejection loss", request=response.request)

        guarded = dict(args, expected_data_environment="live_production")
        async with connection(
            root, token, event_hooks={"response": [discard_rejection]}
        ) as interrupted:
            with pytest.raises(httpx.ReadError, match="synthetic rejection loss"):
                await execute(interrupted, scope, guarded, "environment")
        rejected = await read("environment")
        assert (
            rejected["state"] == "observed" and rejected["observed_status"] == "error"
        )
        assert rejected["error_code"] == "data_environment_mismatch", rejected[
            "error_code"
        ]
        await duplicate(http, scope, guarded, "environment", rejected)
        query = dict(**scope, client_call_id="environment")
        logs = await control(http, "logs", query)
        evidence = await control(http, "evidence", query)
        assert (
            evidence["first_confirmed_anomaly"]["error_category"]
            == "source_unavailable"
        )
        assert any("数据环境不匹配" in row["message"] for row in logs["records"])
        assert len(reads) == 4
        for value in (
            "live_production",
            "main.stations",
            args["expected_query_ref"],
            "Required data environment",
        ):
            assert value not in json.dumps([rejected, logs, evidence])

        # Preserve the action even when the caller never receives the stale-plan response.
        stale = dict(args, expected_query_ref="unrelated-plan")

        async def discard_stale(response):
            await response.aread()
            packet = response.json()["result"]["structuredContent"]
            assert packet["status"] == "error" and packet["data"] == {}
            error = packet["error"]
            assert error["reason"] == "invalid_request"
            assert error["scope"]["executed"] is False
            assert error["scope"]["next_action"] == "prepare_again"
            raise httpx.ReadError("synthetic stale plan loss", request=response.request)

        async with connection(
            root, token, event_hooks={"response": [discard_stale]}
        ) as interrupted:
            with pytest.raises(httpx.ReadError, match="synthetic stale plan loss"):
                await execute(interrupted, scope, stale, "stale")
        rejected = await read("stale")
        assert rejected["error_code"] == "query_ref_mismatch"
        assert (
            rejected["state"] == "observed" and rejected["observed_status"] == "error"
        )
        await duplicate(http, scope, stale, "stale", rejected)
        assert len(reads) == 5
        query = dict(**scope, client_call_id="stale")
        logs = await control(http, "logs", query)
        evidence = await control(http, "evidence", query)
        assert (
            evidence["first_confirmed_anomaly"]["error_category"] == "input_validation"
        )
        assert any("重新预检" in row["message"] for row in logs["records"])
        for value in ("unrelated-plan", "main.stations", "Query or source changed"):
            assert value not in json.dumps([rejected, logs, evidence])

        page = await control(http, "list", scope)
        assert [r["client_call_id"] for r in page["receipts"]] == [
            "leader",
            "queued",
            "upstream",
            "discovery",
            "fresh",
            "environment",
            "stale",
        ]
        for summary in page["receipts"]:
            full = await read(summary["client_call_id"])
            for field in (
                "state",
                "observed_status",
                "request_id",
                "error_code",
                "automatic_retry",
            ):
                assert summary[field] == full[field]
        await control(http, "close", scope)
        assert await read("upstream") == unknown
        closed = await execute(http, scope, args, "after-close")
        assert (
            closed["structuredContent"]["error"]["code"] == "binding_closed"
            and len(reads) == 5
        )
        return dict(
            scope="isolated_synthetic_sqlite",
            model_called=False,
            queued_duplicate_blocked=True,
            client_loss_status=recovered["observed_status"],
            environment_rejection_recovered=True,
            upstream_loss_state=unknown["state"],
            upstream_loss_reason=unknown["error_code"],
            pre_dispatch_reason=failed["error_code"],
            discovery_attempts=len(attempts),
            fresh_request_verified=True,
            closed_binding_read_verified=True,
            duplicate_executions=0,
            stale_preflight_rejection_recovered=True,
            query_method_calls=len(reads),
        )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions for acceptance")
    print(json.dumps(asyncio.run(run(shared_check=exercise)), indent=2))
