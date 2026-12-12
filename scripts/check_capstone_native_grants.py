"""Loopback-only grant transitions using a synthetic SQLite table and native query MCP."""

import asyncio
from contextlib import closing
import json
from pathlib import Path
from secrets import token_hex
import sqlite3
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
    pending = root / "grants.tmp"
    pending.touch(mode=0o600)
    pending.write_text(
        json.dumps({token: dict(providers=providers, mcp_services=services)})
    )
    pending.replace(root / "access.json")


def url(root, filename):
    return json.loads((root / filename).read_text())["url"]


async def register(base, manager, upstream, secret):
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
            service_id=SERVICE,
            name="Synthetic",
            url=upstream,
            authorization="Bearer " + secret,
        )
        plan = await post(
            "/admin/toolsets",
            action="preview_mcp_provider",
            service_id=SERVICE,
            provider_id=PROVIDER,
            provider_name="Synthetic query",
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
            provider_id=PROVIDER,
            enabled=True,
        )
        state = await post(
            "/admin/toolsets",
            action="set_activation",
            toolset_id=PROVIDER + "__structured_query",
            enabled=True,
        )
        assert EXECUTE in state["published_tools"], [
            (s["id"], s.get("provider_enabled"), s.get("enabled"))
            for s in state["toolsets"]
        ]


def verify_denials(events):
    selected = [e for e in events if e.get("tool") == EXECUTE]
    starts = [e for e in selected if e["event"] == "started" and not e.get("stage")]
    assert len(starts) == 4 and len({e["request_id"] for e in starts}) == 4
    assert len(selected) == 16
    for entry, reason in zip(
        starts,
        [None, "authorization_view_changed", "tool_not_authorized", None],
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
            )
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
    return dict(
        execution_requests=len(starts),
        matched_events=len(selected),
        denials_without_dispatch=2,
    )


async def exercise(root, client, token, adapter, traffic, reads):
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
    first = await invoke(EXECUTE, catalog, **args)
    assert first["rows"] == [{"t.ID": "s1"}] and len(reads) == 1
    headers = {"Authorization": "Bearer " + token}
    async with httpx.AsyncClient(headers=headers, trust_env=False, timeout=20) as http:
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
                assert (
                    bound.structuredContent["error"]["code"]
                    == "authorization_view_changed"
                )
                result = await session.call_tool(EXECUTE, args)
                assert result.isError
        assert len(traffic) == before and len(reads) == 1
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
                authorize(root, token, ["unrelated"], [])
                await deny_proxy()
        assert len(reads) == 2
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
        diagnostics=verify_denials(events),
        model_called=False,
        stale_catalog_rejected=True,
        denied_main_route_dispatches=0,
        service_only_discovery=True,
        explicitly_granted_proxy_executions=1,
        proxy_revocation_verified=True,
        restored_query_verified=True,
        total_executions=len(reads),
    )


async def run():
    from capstone_agent import data_gateway_mcp as adapter
    from epri_query.server import create_app
    from epri_query.database.exploration import Exploration

    with TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        root = Path(folder)
        token, manager, secret = (token_hex(24) for _ in range(3))
        patch.setenv("DATA_GATEWAY_STATE_DIR", str(root / "state"))
        patch.setenv("DATA_GATEWAY_ACCESS_FILE", str(root / "access.json"))
        patch.setenv("DATA_GATEWAY_DIAGNOSTICS_PATH", str(root / "calls.jsonl"))
        authorize(root, token, [PROVIDER], [])
        path = root / "fixture.sqlite"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript(
                "CREATE TABLE stations(ID TEXT PRIMARY KEY); INSERT INTO stations VALUES('s1');"
            )
        reads, traffic = [], []
        original = Exploration.query

        def record(self, *args, **kwargs):
            reads.append(1)
            return original(self, *args, **kwargs)

        patch.setattr(Exploration, "query", record)
        native, _ = create_app(
            dict(
                driver="sqlite",
                data_path=str(path),
                source_id="synthetic",
                schemas=["main"],
                allowed_tables=["main.stations"],
            ),
            secret,
        )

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
            serve(root, observed, adapter) as native_connect,
            serve(root, app, adapter) as connect,
        ):
            native_connect("native.json", secret)
            client = connect("reader.json", token)
            await register(
                url(root, "reader.json").removesuffix("/mcp"),
                manager,
                url(root, "native.json"),
                secret,
            )
            report = await exercise(root, client, token, adapter, traffic, reads)
            log = (root / "calls.jsonl").read_text()
            assert all(value not in log for value in (token, manager, secret))
            return report


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions for acceptance")
    print(json.dumps(asyncio.run(run()), indent=2))
