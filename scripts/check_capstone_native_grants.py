"""Loopback-only grant transitions using a synthetic SQLite table and native query MCP."""

import argparse
import asyncio
from contextlib import AsyncExitStack, asynccontextmanager, closing
import json
from pathlib import Path
from secrets import token_hex
import sqlite3
from threading import Event
from tempfile import TemporaryDirectory

import httpx
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client
import pytest

from data_gateway.http_middleware import BearerMiddleware
from data_gateway.server import create_server
from data_gateway.progressive_discovery import EXTENSION
from data_gateway.service import Gateway
from scripts.check_capstone_months import serve

PROVIDER = "epri-query"
SERVICE = "synthetic-query"
EXECUTE = PROVIDER + "__execute_data_query"
PREPARE = PROVIDER + "__prepare_data_query"


def authorize(root, token, providers, services):
    write_grants(root, {token: dict(providers=providers, mcp_services=services)})


def write_grants(root, grants):
    pending = root / "grants.tmp"
    pending.touch(mode=0o600)
    pending.write_text(json.dumps(grants))
    pending.replace(root / "access.json")


def url(root, filename):
    return json.loads((root / filename).read_text())["url"]


async def register_group(base, manager, upstream, secret, service, provider, group):
    async with httpx.AsyncClient(
        base_url=base,
        headers={"Authorization": "Bearer " + manager},
        trust_env=False,
        timeout=30,
    ) as http:

        async def post(path, **body):
            result = await http.post(path, json=body)
            assert result.status_code == 200, (body["action"], result.status_code)
            assert secret not in result.text
            return result.json()

        await post(
            "/admin/mcp-services",
            action="register",
            service_id=service,
            name=service,
            url=upstream,
            authorization="Bearer " + secret,
        )
        plan = await post(
            "/admin/toolsets",
            action="preview_mcp_provider",
            service_id=service,
            provider_id=provider,
            provider_name=provider,
        )
        assert not plan["preview"]["removed"] and not plan["refresh"]["pending"]
        await post(
            "/admin/toolsets",
            action="apply_mcp_refresh",
            ticket=plan["ticket"],
            generation=plan["preview"]["generation"],
            allow_removals=False,
        )

        await post(
            "/admin/toolsets",
            action="set_activation",
            provider_id=provider,
            enabled=True,
        )
        state = await post(
            "/admin/toolsets",
            action="set_activation",
            toolset_id=provider + "__" + group,
            enabled=True,
        )
        return state


async def register(base, manager, upstream, secret):
    state = await register_group(
        base, manager, upstream, secret, SERVICE, PROVIDER, "structured_query"
    )
    assert EXECUTE in state["published_tools"], [
        (s["id"], s.get("provider_enabled"), s.get("enabled"))
        for s in state["toolsets"]
    ]

    return provider_state(state, True)


def provider_state(state, online):
    groups = [
        g
        for g in state["toolsets"]
        if g.get("metadata", {}).get("provider_id") == PROVIDER
    ]
    assert groups and all(g["provider_enabled"] is online for g in groups)
    selected = {g["id"]: g["enabled"] for g in groups}
    assert selected[PROVIDER + "__structured_query"] is True
    published = {
        name for name in state["published_tools"] if name.startswith(PROVIDER + "__")
    }
    assert published == {name for g in groups for name in g["published_tools"]}
    if online:
        assert {EXECUTE, PREPARE} <= published
    else:
        assert not published
    return selected, published


async def switch_provider(http, endpoint, manager, enabled):
    response = await http.post(
        endpoint.removesuffix("/mcp") + "/admin/toolsets",
        headers={"Authorization": "Bearer " + manager},
        json=dict(action="set_activation", provider_id=PROVIDER, enabled=enabled),
    )
    assert response.status_code == 200
    return provider_state(response.json(), enabled)


def verify_denials(events, *, publication=False, inflight=False, queued=False):
    changed = "publication_changed" if publication else "authorization_view_changed"
    selected = [e for e in events if e.get("tool") == EXECUTE]
    starts = [e for e in selected if e["event"] == "started" and not e.get("stage")]
    if queued:
        assert inflight and len(starts) == 5 and len(selected) == 20
        request = starts[1]["request_id"]
        waiting = [e for e in selected if e["request_id"] == request]
        assert [e.get("stage") for e in waiting] == [
            None,
            "tool.execute",
            "tool.execute",
            None,
        ]
        assert [e["event"] for e in waiting] == ["started"] * 2 + ["finished"] * 2
        assert waiting[:2] == selected[3:5]
        # Worker cannot dequeue until the first upstream span has closed.
        assert selected[9].get("stage") == "upstream.mcp"
        assert selected[9]["event"] == "finished"
        assert selected.index(waiting[3]) < selected.index(starts[-1])
        assert waiting[1]["parent_span_id"] == waiting[0]["span_id"]
        for start, end in zip(waiting[:2], reversed(waiting[2:]), strict=True):
            assert start["span_id"] == end["span_id"]
            assert end["status"] in {"error", "failed"} and end["error_code"] == changed
        other = [e for e in selected if e["request_id"] != request]
        result = verify_denials(other, publication=publication, inflight=True)
        return dict(
            result,
            execution_requests=5,
            matched_events=20,
            denials_without_dispatch=3,
            queued_rejection=changed,
        )
    assert len(starts) == 4 and len({e["request_id"] for e in starts}) == 4
    assert len(selected) == 16
    for entry, reason in zip(
        starts,
        [
            None,
            changed,
            "tool_not_available" if publication else "tool_not_authorized",
            None,
        ],
        strict=True,
    ):
        span = [e for e in selected if e["request_id"] == entry["request_id"]]
        assert (
            span[-1]["event"] == "finished" and span[-1]["span_id"] == entry["span_id"]
        )
        if reason:
            assert len(span) == 2 and not any(e.get("stage") for e in span)
            assert (
                span[-1]["status"] in {"error", "failed"}
                and span[-1].get("error_code") == reason
            ), (reason, span[-1].get("status"), span[-1].get("error_code"))
        else:
            assert [e.get("stage") for e in span] == [
                None,
                "tool.execute",
                "upstream.mcp",
                "upstream.mcp",
                "tool.execute",
                None,
            ]
            assert [e["event"] for e in span] == ["started"] * 3 + ["finished"] * 3
            assert [e["span_id"] for e in span[:3]] == [
                e["span_id"] for e in reversed(span[3:])
            ]
            assert span[1]["parent_span_id"] == span[0]["span_id"]
            assert span[2]["parent_span_id"] == span[1]["span_id"]
            assert all(e.get("status") == "ok" for e in span[3:])
    if inflight:
        # Each request's structure was checked above. The two refused calls
        # must fit entirely between upstream start and finish of the first.
        assert [e["request_id"] for e in selected] == [
            starts[i]["request_id"] for i in [0] * 3 + [1, 1, 2, 2] + [0] * 3 + [3] * 6
        ]
    return dict(
        **(dict(denials_during_upstream_call=2) if inflight else {}),
        execution_requests=len(starts),
        matched_events=len(selected),
        denials_without_dispatch=2,
    )


class ReadGate:
    """Hold the first synthetic query in the native MCP worker before SQL."""

    def __init__(self):
        self.loop = asyncio.get_running_loop()
        self.entered = asyncio.Event()
        self.release = Event()

    def wait_in_worker(self):
        self.loop.call_soon_threadsafe(self.entered.set)
        if not self.release.wait(20):
            raise TimeoutError("Transition did not finish before the read deadline")


@asynccontextmanager
async def first_query(call, gate):
    task = asyncio.create_task(call)
    try:
        if gate is None:
            await task
        else:
            await asyncio.wait_for(gate.entered.wait(), timeout=15)
            assert not task.done()
        yield task
    finally:
        if gate:
            gate.release.set()
        await task


async def queued_query(endpoint, http, args):
    async with streamable_http_client(endpoint, http_client=http) as (
        reader,
        writer,
        _,
    ):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            return await session.call_tool(EXECUTE, args)


async def wait_for_queue(task, count=1):
    from data_gateway.mcp_session_pool import POOL

    async with asyncio.timeout(10):
        while True:
            if task.done():
                await task
                raise AssertionError("Second request finished before queuing")
            for lane in POOL._lanes.values():
                calls = [
                    c for c in lane._pending if c.native_name == "execute_data_query"
                ]
                if (
                    len(calls) == count + 1
                    and sum(c.sent for c in calls) == 1
                    and lane._receive.statistics().current_buffer_used == count
                ):
                    return
            await asyncio.sleep(0.01)


async def exercise(
    root,
    client,
    token,
    adapter,
    traffic,
    reads,
    initial,
    *,
    publication_manager=None,
    gate=None,
    queued=False,
):
    publication = publication_manager is not None
    endpoint = url(root, "reader.json")
    request = dict(
        table="main.stations",
        columns=["t.ID"],
        filters=[dict(field="t.ID", op="eq", value="s1")],
        limit=1,
    )
    catalog = await client.prepare()

    def key(name, view):
        (found,) = [k for k, v in view["tools"].items() if v["name"] == name]
        return found

    async def invoke(name, view, **args):
        reply = await client.call(key(name, view), args, view)
        assert not reply.get("isError")
        packet = reply["structuredContent"]
        assert packet["status"] == "ok"
        return packet["data"]

    plan = await invoke(PREPARE, catalog, request=request)
    assert plan["execution_allowed"] and not plan["query_executed"] and not reads
    args = dict(request=request, expected_query_ref=plan["query_ref"])
    headers = {"Authorization": "Bearer " + token}
    async with (
        httpx.AsyncClient(headers=headers, trust_env=False, timeout=20) as http,
        asyncio.TaskGroup() as tasks,
        first_query(invoke(EXECUTE, catalog, **args), gate) as pending,
    ):
        assert len(reads) == 1
        if queued:
            waiting = tasks.create_task(queued_query(endpoint, http, args))
            await wait_for_queue(waiting)
        proxy = endpoint + "/services/" + SERVICE
        before = len(traffic)

        async def deny_proxy():
            before = len(traffic)
            assert (await http.get(proxy)).status_code == 403
            response = await http.post(
                proxy,
                headers={"Accept": "application/json, text/event-stream"},
                json=dict(
                    jsonrpc="2.0",
                    id=1,
                    method="tools/call",
                    params=dict(name="execute_data_query", arguments=args),
                ),
            )
            assert response.status_code == 403 and len(traffic) == before

        if publication:
            selected, _ = await switch_provider(
                http, endpoint, publication_manager, False
            )
            assert selected == initial[0]
            before = len(traffic)
        else:
            await deny_proxy()
            authorize(root, token, [], [SERVICE])
        try:
            await invoke(EXECUTE, catalog, **args)
        except adapter.GatewayError as exc:
            assert str(exc) == "gateway_publication_changed", str(exc)
        else:
            raise AssertionError("stale catalog accepted")
        restricted = await client.prepare()
        assert not any(
            t["name"].startswith(PROVIDER + "__") for t in restricted["tools"].values()
        )
        async with streamable_http_client(endpoint, http_client=http) as (
            reader,
            writer,
            _,
        ):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                # Submit the original binding separately because Capstone detects a
                # changed publication before sending the stale business request.
                view = catalog["progressive"]
                previous = {
                    EXTENSION: dict(
                        version="1",
                        access_view_id=view["access_view_id"],
                        expected_publication_revision=view["publication_revision"],
                        expected_tool_contract_revision=catalog["tools"][
                            key(EXECUTE, catalog)
                        ]["progressive"]["tool_contract_revision"],
                    )
                }
                bound = await session.send_request(
                    types.ClientRequest(
                        types.CallToolRequest(
                            params=types.CallToolRequestParams(
                                name=EXECUTE,
                                arguments=args,
                                _meta=types.RequestParams.Meta.model_validate(previous),
                            )
                        )
                    ),
                    types.CallToolResult,
                )
                assert bound.isError and bound.structuredContent["executed"] is False
                assert bound.structuredContent["error"]["code"] == (
                    "publication_changed"
                    if publication
                    else "authorization_view_changed"
                )
                result = await session.call_tool(EXECUTE, args)
                assert result.isError
        assert len(traffic) == before and len(reads) == 1
        if gate:
            assert not pending.done()
            gate.release.set()
        first = await pending
        if queued:
            blocked = await waiting
            assert blocked.isError, "Queued call executed after access changed"
            assert blocked.structuredContent["executed"] is False
            assert blocked.structuredContent["error"]["code"] == (
                "publication_changed" if publication else "authorization_view_changed"
            )
            assert len(traffic) == before
        assert first["rows"] == [{"t.ID": "s1"}] and len(reads) == 1
        async with streamable_http_client(proxy, http_client=http) as (
            reader,
            writer,
            _,
        ):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                tools = await session.list_tools()
                assert "execute_data_query" in [t.name for t in tools.tools]
                # Explicit native-service access remains a separate grant.
                native = await session.call_tool("execute_data_query", args)
                assert (
                    not native.isError
                    and native.structuredContent["data"]["rows"] == first["rows"]
                )
                assert len(traffic) > before and len(reads) == 2
                if not publication:
                    authorize(root, token, ["unrelated"], [])
                    await deny_proxy()
        assert len(reads) == 2
        if publication:
            assert (
                await switch_provider(http, endpoint, publication_manager, True)
                == initial
            )
        else:
            authorize(root, token, [PROVIDER], [])
        restored = await client.prepare()
        fresh = await invoke(PREPARE, restored, request=request)
        after = await invoke(
            EXECUTE, restored, request=request, expected_query_ref=fresh["query_ref"]
        )
        assert after["rows"] == first["rows"] and len(reads) == 3
    log = (root / "calls.jsonl").read_text()
    assert plan["query_ref"] not in log and "main.stations" not in log
    events = [json.loads(line) for line in log.splitlines()]
    return dict(
        scope="isolated_synthetic_sqlite",
        diagnostics=verify_denials(
            events, publication=publication, inflight=gate is not None, queued=queued
        ),
        **(dict(dispatched_read_completed_once=True) if gate else {}),
        model_called=False,
        stale_catalog_rejected=True,
        denied_main_route_dispatches=0,
        **(
            dict(
                provider_offline_verified=True,
                toolset_selection_preserved=True,
                independent_proxy_while_offline=True,
            )
            if publication
            else dict(service_only_discovery=True, proxy_revocation_verified=True)
        ),
        explicitly_granted_proxy_executions=1,
        restored_query_verified=True,
        total_executions=len(reads),
    )


async def run(
    *,
    publication=False,
    inflight=False,
    queued=False,
    evidence_check=None,
    shared_check=None,
    with_catalog=False,
    second_query_source=None,
    metadata_only=False,
    require_read_constraints=False,
    require_query_ref=False,
    extra_query_tables=(),
    extra_catalog_tables=(),
):
    from capstone_agent import data_gateway_mcp as adapter
    from epri_query.server import create_app
    from epri_query.database.exploration import Exploration

    with TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        root = Path(folder)
        token, manager, secret = (token_hex(24) for _ in range(3))
        patch.setenv("DATA_GATEWAY_STATE_DIR", str(root / "state"))
        patch.setenv("DATA_GATEWAY_ACCESS_FILE", str(root / "access.json"))
        patch.setenv("DATA_GATEWAY_DIAGNOSTICS_PATH", str(root / "calls.jsonl"))
        providers = [PROVIDER, "epri-catalog"] if with_catalog else [PROVIDER]
        query_providers = [PROVIDER]
        if second_query_source:
            providers.append("query-secondary")
            query_providers.append("query-secondary")
        authorize(root, token, providers, [SERVICE] if publication else [])
        path = root / "fixture.sqlite"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript(
                "CREATE TABLE stations(ID TEXT PRIMARY KEY); INSERT INTO stations VALUES('s1');"
            )
        reads, traffic = [], []
        gate = ReadGate() if inflight or queued or shared_check else None
        original = Exploration.query

        def record(self, *args, **kwargs):
            reads.append(1)
            if gate and len(reads) == 1:
                gate.wait_in_worker()
            return original(self, *args, **kwargs)

        patch.setattr(Exploration, "query", record)
        query_config = dict(
            driver="sqlite",
            data_path=str(path),
            source_id="synthetic",
            schemas=["main"],
            allowed_tables=["main.SG_CON_PWRGRID_B", *extra_query_tables]
            if with_catalog
            else ["main.stations"],
            instance_id="fixture-query",
            require_query_ref=require_query_ref,
            require_read_constraints=require_read_constraints,
            data_environment="synthetic",
        )
        native, _ = create_app(query_config, secret)

        async def observed(scope, receive, send):
            if scope["type"] == "http":
                traffic.append(1)
            await native(scope, receive, send)

        config = root / "gateway.json"
        config.write_text(
            json.dumps(
                dict(
                    limits=dict(cache_path=None),
                    data_backend="database",
                    database=dict(
                        driver="sqlite",
                        data_path=str(path),
                        source_id="fixture",
                        schemas=["main"],
                    ),
                    toolset_sources=[],
                )
            )
        )
        server = create_server(Gateway.from_file(config))
        app = BearerMiddleware(server.streamable_http_app(), token_hex(24), manager)
        async with (
            AsyncExitStack() as stack,
            serve(root, observed, adapter) as native_connect,
            serve(root, app, adapter) as connect,
        ):
            native_connect("native.json", secret)
            client = connect("reader.json", token)
            initial = await register(
                url(root, "reader.json").removesuffix("/mcp"),
                manager,
                url(root, "native.json"),
                secret,
            )
            if with_catalog:
                from epri_catalog.server import create_app as catalog_app

                catalog_secret = token_hex(24)
                directory, _ = catalog_app(
                    dict(
                        driver="sqlite",
                        data_path=str(path),
                        source_id="synthetic",
                        instance_id="fixture-catalog",
                        require_read_constraints=require_read_constraints,
                        data_environment="synthetic",
                        schemas=["main"],
                        catalog_schema="main",
                        allowed_tables=["main.SG_CON_PWRGRID_B", *extra_catalog_tables],
                    ),
                    catalog_secret,
                )
                catalog_connect = await stack.enter_async_context(
                    serve(root, directory, adapter)
                )
                catalog_connect("catalog.json", catalog_secret)
                await register_group(
                    url(root, "reader.json").removesuffix("/mcp"),
                    manager,
                    url(root, "catalog.json"),
                    catalog_secret,
                    "synthetic-catalog",
                    "epri-catalog",
                    "directory_objects",
                )
            if second_query_source:
                secondary_secret = token_hex(24)
                secondary, _ = create_app(
                    dict(
                        query_config,
                        source_id=second_query_source,
                        instance_id="fixture-secondary",
                        provider_id="query-secondary",
                    ),
                    secondary_secret,
                )
                secondary_connect = await stack.enter_async_context(
                    serve(root, secondary, adapter)
                )
                secondary_connect("secondary.json", secondary_secret)
                await register_group(
                    url(root, "reader.json").removesuffix("/mcp"),
                    manager,
                    url(root, "secondary.json"),
                    secondary_secret,
                    "synthetic-secondary",
                    "query-secondary",
                    "structured_query",
                )
            if with_catalog or evidence_check or second_query_source:
                async with httpx.AsyncClient(
                    base_url=url(root, "reader.json").removesuffix("/mcp"),
                    headers={"Authorization": "Bearer " + manager},
                    trust_env=False,
                ) as http:
                    for provider in query_providers:
                        response = await http.post(
                            "/admin/toolsets",
                            json=dict(
                                action="set_activation",
                                toolset_id=f"{provider}__query_schema",
                                enabled=True,
                            ),
                        )
                        response.raise_for_status()
                        if metadata_only:
                            response = await http.post(
                                "/admin/toolsets",
                                json=dict(
                                    action="set_activation",
                                    toolset_id=f"{provider}__structured_query",
                                    enabled=False,
                                ),
                            )
                            response.raise_for_status()
                            assert not {
                                f"{provider}__prepare_data_query",
                                f"{provider}__execute_data_query",
                            }.intersection(response.json()["published_tools"])
            if shared_check:
                patch.setenv(
                    "DATA_GATEWAY_INVESTIGATION_EVIDENCE_EXPORT", "allow_sanitized"
                )
                report = await shared_check(root, token, client, path, gate, reads)
            elif evidence_check:
                report = await evidence_check(client, path)
            else:
                report = await exercise(
                    root,
                    client,
                    token,
                    adapter,
                    traffic,
                    reads,
                    initial,
                    gate=gate,
                    queued=queued,
                    publication_manager=manager if publication else None,
                )
            log = (root / "calls.jsonl").read_text()
            assert all(value not in log for value in (token, manager, secret))
            if with_catalog:
                assert catalog_secret not in log
            if second_query_source:
                assert secondary_secret not in log
            return report


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions for acceptance")
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--publication",
        action="store_true",
        help="Toggle workbench publication with fixed grants",
    )
    parser.add_argument(
        "--inflight",
        action="store_true",
        help="Switch access while the first native query is in progress",
    )
    parser.add_argument(
        "--queued",
        action="store_true",
        help="Queue a second query before the transition",
    )
    print(json.dumps(asyncio.run(run(**vars(parser.parse_args()))), indent=2))
