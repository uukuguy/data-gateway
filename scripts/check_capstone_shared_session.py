"""Two synthetic subjects sharing a native MCP lane, with independent receipts."""

import asyncio
from functools import partial
from contextlib import closing
import json
from secrets import token_hex
import sqlite3

import httpx

from scripts.check_capstone_native_grants import (
    EXECUTE,
    PREPARE,
    PROVIDER,
    first_query,
    run,
    url,
    wait_for_queue,
    write_grants,
)

CALL = "shared-call"
OWNER = dict(workspace_id="same-workspace", investigation_id="same-study")


async def rpc(http, method, **params):
    response = await http.post(
        "/mcp", json=dict(jsonrpc="2.0", id=1, method=method, params=params)
    )
    assert response.status_code == 200
    return response.json()["result"]


async def control(http, operation, body, *, denied=False):
    response = await http.post("/investigations/v1/" + operation, json=body)
    assert response.headers["cache-control"] == "no-store"
    if denied:
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "receipt_not_visible"
    else:
        assert response.status_code == 200, (operation, response.status_code)
    return response.json()


async def bind(http):
    init = await rpc(
        http,
        "initialize",
        protocolVersion="2025-06-18",
        capabilities={},
        clientInfo=dict(name="shared-test", version="1"),
    )
    instance = init["capabilities"]["experimental"]["data-gateway/identity"][
        "instance_id"
    ]
    bound = await control(
        http, "bind", dict(**OWNER, idempotency_key="same-key", instance_id=instance)
    )
    return dict(**OWNER, binding_handle=bound["binding_handle"])


async def execute(http, binding, args, call=CALL):
    return await rpc(
        http,
        "tools/call",
        name=EXECUTE,
        arguments=args,
        _meta={
            "gateway/diagnostics": dict(client_call_id=call),
            "gateway/investigation": dict(
                contract_version="gateway-investigation/1", **binding
            ),
        },
    )


async def hidden(http, body):
    for route in ("read", "logs", "evidence"):
        await control(http, route, body, denied=True)


def verify(receipt, logs, evidence, *, rejected):
    status = "error" if rejected else "ok"
    assert receipt["state"] == "observed" and receipt["observed_status"] == status
    assert receipt["client_call_id"] == CALL and receipt["tool"] == EXECUTE
    assert (
        receipt["phase_read_status"]
        == logs["log_read_status"]
        == evidence["evidence_status"]
        == "retained"
    )
    assert not any(part["truncated"] for part in (receipt, logs, evidence))
    assert receipt["error_code"] == ("authorization_view_changed" if rejected else None)
    stages = ["tool.execute"] if rejected else ["tool.execute", "upstream.mcp"]
    assert [p["stage"] for p in receipt["phases"]] == stages
    assert all(
        p["status"] in ({"failed", "error"} if rejected else {"ok"})
        for p in receipt["phases"]
    )
    expected = ["gateway.call", *stages]
    assert [(r["stage"], r["event"]) for r in logs["records"]] == (
        [(s, "started") for s in expected]
        + [(s, "finished") for s in reversed(expected)]
    )
    assert logs["next_cursor"] is None
    assert evidence["observed_status"] == status
    anomaly = evidence["first_confirmed_anomaly"]
    if rejected:
        assert (
            anomaly
            and anomaly["component"] == "gateway"
            and anomaly["stage_category"] == "execute"
            and anomaly["error_category"] == "access_denied"
        )
        assert all("授权范围已变更" in r["message"] for r in logs["records"][-2:])
    else:
        assert anomaly is None
    assert receipt["request_id"] not in json.dumps([logs, evidence])


async def check_pages(
    http, other, scope, foreign_scope, query, foreign_query, expected, receipt
):
    head = await control(http, "list", dict(**scope, limit=1))
    assert head["next_cursor"]
    await control(
        other, "list", dict(**foreign_scope, cursor=head["next_cursor"]), denied=True
    )
    tail = await control(http, "list", dict(**scope, cursor=head["next_cursor"]))
    assert tail["next_cursor"] is None
    items = head["receipts"] + tail["receipts"]
    assert [r["client_call_id"] for r in items] == expected
    assert len({r["request_id"] for r in items}) == 2
    (match,) = (r for r in items if r["client_call_id"] == CALL)
    for field in ("request_id", "observed_status", "error_code"):
        assert match[field] == receipt[field]
    logs = await control(http, "logs", query)
    page = await control(http, "logs", dict(**query, limit=1))
    assert page["next_cursor"]
    await control(
        other, "logs", dict(**foreign_query, cursor=page["next_cursor"]), denied=True
    )
    rest = await control(http, "logs", dict(**query, cursor=page["next_cursor"]))
    assert (
        rest["next_cursor"] is None
        and page["records"] + rest["records"] == logs["records"]
    )


async def prepare(client, view, key):
    request = dict(
        table="main.stations",
        columns=["t.ID"],
        filters=[dict(field="t.ID", op="eq", value=key)],
        limit=1,
    )
    (name,) = (k for k, t in view["tools"].items() if t["name"] == PREPARE)
    reply = await client.call(name, dict(request=request), view)
    data = reply["structuredContent"]["data"]
    assert data["execution_allowed"] and not data["query_executed"]
    return dict(request=request, expected_query_ref=data["query_ref"])


def connection(root, key, **options):
    return httpx.AsyncClient(
        base_url=url(root, "reader.json").removesuffix("/mcp"),
        **options,
        trust_env=False,
        timeout=30,
        headers={
            "Authorization": "Bearer " + key,
            "Accept": "application/json, text/event-stream",
        },
    )


async def exercise(root, token, client, path, gate, reads, *, revoked_first):
    peer = token_hex(24)

    def grants(revoked=False):
        write_grants(
            root,
            {
                token: dict(
                    providers=["unrelated" if revoked else PROVIDER],
                    investigation_subject="alpha",
                ),
                peer: dict(providers=[PROVIDER], investigation_subject="beta"),
            },
        )

    grants()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO stations VALUES ('s2'),('s3')")
    view = await client.prepare()

    first, left, right = [await prepare(client, view, "s" + str(i)) for i in (1, 2, 3)]

    async with connection(root, token) as a, connection(root, peer) as b:
        alpha, beta = await bind(a), await bind(b)
        assert alpha != beta
        qa, qb = (dict(**scope, client_call_id=CALL) for scope in (alpha, beta))
        async with (
            asyncio.TaskGroup() as tasks,
            first_query(execute(b, beta, first, "leader"), gate) as leader,
        ):
            queue = [(a, alpha, left), (b, beta, right)]
            if not revoked_first:
                queue.reverse()
            pending = {}
            for position, (http, scope, args) in enumerate(queue, 1):
                pending[http] = tasks.create_task(execute(http, scope, args))
                await wait_for_queue(pending[http], position)
            denied, kept = pending[a], pending[b]
            assert len(reads) == 1 and not any(t.done() for t in [denied, kept, leader])
            grants(True)
            gate.release.set()
        assert leader.result()["structuredContent"]["data"]["rows"] == [{"t.ID": "s1"}]
        packet = denied.result()["structuredContent"]
        assert (
            packet["executed"] is False
            and packet["error"]["code"] == "authorization_view_changed"
        )
        assert kept.result()["structuredContent"]["data"]["rows"] == [{"t.ID": "s3"}]
        assert len(reads) == 2
        await hidden(a, qa)
        accepted = await control(b, "read", qb)
        grants()
        refused = await control(a, "read", qa)
        assert accepted["request_id"] != refused["request_id"]
        for http, own, other, receipt, foreign, rejected in (
            (a, qa, qb, refused, accepted, True),
            (b, qb, qa, accepted, refused, False),
        ):
            await hidden(http, other)
            crossed = dict(own)
            crossed.pop("client_call_id")
            await hidden(http, dict(**crossed, request_id=foreign["request_id"]))
            logs = await control(http, "logs", own)
            evidence = await control(http, "evidence", own)
            verify(receipt, logs, evidence, rejected=rejected)
            assert not any(
                x in json.dumps([receipt, logs, evidence])
                for x in (
                    alpha["binding_handle"],
                    beta["binding_handle"],
                    "main.stations",
                    token,
                    peer,
                    left["expected_query_ref"],
                    right["expected_query_ref"],
                )
            )
        for http, scope, args, receipt in (
            (a, alpha, left, refused),
            (b, beta, right, accepted),
        ):
            duplicate = (await execute(http, scope, args))["structuredContent"]
            assert duplicate["error"]["code"] == "call_already_registered"
            assert duplicate["receipt"]["request_id"] == receipt["request_id"]
            changed = right if http is a else left
            conflict = (await execute(http, scope, changed))["structuredContent"]
            assert conflict["error"]["code"] == "call_conflict"
            assert "receipt" not in conflict
        assert len(reads) == 2
        fresh = await execute(a, alpha, await prepare(client, view, "s2"), "restored")
        assert (
            fresh["structuredContent"]["data"]["rows"] == [{"t.ID": "s2"}]
            and len(reads) == 3
        )
        await check_pages(a, b, alpha, beta, qa, qb, [CALL, "restored"], refused)
        await check_pages(b, a, beta, alpha, qb, qa, ["leader", CALL], accepted)
        assert peer not in (root / "calls.jsonl").read_text()
        return dict(
            scope="isolated_synthetic_sqlite",
            model_called=False,
            shared_lane_verified=True,
            queued_callers=2,
            revoked_before_dispatch=1,
            unaffected_queue_completed=True,
            receipts_verified=2,
            authorization_anomaly_verified=True,
            revoked_queue_position=1 if revoked_first else 2,
            hidden_control_reads=19,
            receipt_and_log_pagination_verified=True,
            rejected_call_conflicts=2,
            duplicate_executions=0,
            restored_query_verified=True,
            total_executions=len(reads),
        )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions for acceptance")

    async def main():
        return [
            await run(shared_check=partial(exercise, revoked_first=first))
            for first in (True, False)
        ]

    print(json.dumps(asyncio.run(main()), indent=2))
