"""Exercise a synthetic query from the authorized catalog, without public tool names."""

import asyncio
from contextlib import closing
import json
from pathlib import Path
from secrets import token_hex, randbelow
import sqlite3
from tempfile import TemporaryDirectory

import httpx
import pytest

from data_gateway.http_middleware import BearerMiddleware
from data_gateway.server import create_server
from data_gateway.service import Gateway
from data_gateway.toolset_import import discover, draft
from scripts.check_capstone_months import serve
from scripts.check_capstone_catalog import fingerprint
from scripts.check_capstone_sources import description_keys, identity


def path_from_catalog(catalog):
    """Only a unique five-stage query path can be used for this task."""
    tools = catalog["tools"]
    by_name = {item["name"]: key for key, item in tools.items()}
    if len(by_name) != len(tools):
        return None
    paths = []
    for provider, start in description_keys(catalog).items():
        stack = [[start]]
        while stack:
            path = stack.pop()
            if len(path) == 5:
                paths.append(path)
                if len(paths) > 1:
                    return None
                continue
            capability = tools[path[-1]]["progressive"]["capability"]
            if "companion_tools" in capability.get("truncated_fields", []):
                return None
            semantics = capability["semantics"]
            companions = semantics.get("companion_tools")
            if not isinstance(companions, list):
                continue
            if len(companions) > 6 or not all(isinstance(n, str) for n in companions):
                return None
            for name in companions:
                target = by_name.get(name)
                if (
                    target
                    and target not in path
                    and tools[target]["progressive"]["provider_id"] == provider
                ):
                    stack.append([*path, target])
    return paths[0] if paths else None


async def query_route(client, catalog):
    route = path_from_catalog(catalog)
    if not route:
        return "no_unique_authorized_path", None
    contracts = await client.exact_contracts(route, catalog)
    for key, fields in zip(
        route,
        [
            set(),
            {"limit", "offset", "query", "refresh"},
            {"table"},
            {"request"},
            {"request", "expected_query_ref"},
        ],
        strict=True,
    ):
        tool = contracts[key]
        effects = tool["annotations"]
        if (
            effects.get("readOnlyHint") is not True
            or effects.get("destructiveHint") is not False
            or effects.get("openWorldHint") is not False
        ):
            return "unsafe_tool", None
        props = set(tool["inputSchema"]["properties"])
        if props != (
            fields
            | {
                "expected_data_environment",
                "expected_source_sha256",
                "expected_service_sha256",
            }
            if fields
            else set()
        ):
            return "unsupported_contract", None
    return "ok", route


async def count_keys(client, expected):
    catalog = await client.prepare()
    status, route = await query_route(client, catalog)
    if not route:
        return status, None
    description, search, describe, prepare, execute = route
    source, service, environment = identity(await client.call(description, {}, catalog))
    if environment != expected:
        return "environment_mismatch", None
    revision = None

    async def call(key, **args):
        nonlocal revision
        result = await client.call(
            key,
            dict(
                args,
                expected_data_environment=expected,
                expected_source_sha256=fingerprint(source),
                expected_service_sha256=fingerprint(service),
            ),
            catalog,
        )
        packet = result["structuredContent"]
        assert not result.get("isError") and packet["status"] == "ok"
        origin = packet["provenance"]
        assert (
            origin["source_instance"],
            origin["service_instance"],
            origin["data_environment"],
        ) == (source, service, environment)
        data = packet["data"]
        revision = revision or data["source_revision"]
        assert revision and revision == data["source_revision"]
        return data

    page = await call(search, limit=2)
    if page["next_offset"] is not None or len(page["tables"]) != 1:
        return "table_not_unique", None
    table = page["tables"][0]
    assert table["readable"]
    schema = await call(describe, table=table["table_ref"])
    assert schema["table_ref"] == table["table_ref"] and schema["readable"]
    if len(schema["primary_key"]) != 1:
        return "no_single_key", None
    request = dict(
        table=schema["table_ref"],
        aggregates=[
            {
                "op": "count_distinct",
                "field": "t." + schema["primary_key"][0],
                "as": "n",
            }
        ],
        limit=1,
    )
    plan = await call(prepare, request=request)
    assert (
        plan["execution_allowed"] and not plan["query_executed"] and plan["query_ref"]
    )
    result = await call(execute, request=request, expected_query_ref=plan["query_ref"])
    assert result["query_ref"] == plan["query_ref"] and result["query_executed"]
    assert result["whole_result_returned"] and not result["truncated"]
    (row,) = result["rows"]
    return "ok", row["n"]


async def run(root, patch):
    from capstone_agent import data_gateway_mcp as adapter
    from epri_query.server import create_app
    from epri_query.database.exploration import Exploration

    token, upstream, manager = (token_hex(24) for _ in range(3))
    patch.setenv("DATA_GATEWAY_STATE_DIR", str(root / "state"))
    patch.setenv("DATA_GATEWAY_DIAGNOSTICS_PATH", str(root / "events.jsonl"))
    patch.setenv("MCP_AUTH_NAVIGATION", "Bearer " + upstream)
    db = root / "example.db"
    table, column = "sample_" + token_hex(5), "key_" + token_hex(5)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(f"CREATE TABLE {table} ({column} INTEGER PRIMARY KEY)")
        conn.executemany(
            f"INSERT INTO {table} VALUES (?)", [(i,) for i in range(2 + randbelow(50))]
        )
        total = len(conn.execute(f"SELECT {column} FROM {table}").fetchall())
    count = 0
    original = Exploration.query

    def counted(*args, **kwargs):
        nonlocal count
        count += 1
        return original(*args, **kwargs)

    patch.setattr(Exploration, "query", counted)
    app, _ = create_app(
        dict(
            driver="sqlite",
            data_path=str(db),
            source_id=token_hex(8),
            instance_id=token_hex(8),
            data_environment="synthetic",
            schemas=["main"],
            allowed_tables=["main." + table],
        ),
        upstream,
    )
    async with serve(root, app, adapter) as make:
        make("upstream.json", upstream)
        connection = dict(
            kind="mcp",
            url=json.loads((root / "upstream.json").read_text())["url"],
            environment_id=None,
            headers_env={"Authorization": "MCP_AUTH_NAVIGATION"},
        )
        tools = await discover(connection)
        aliases = {n: "entry_" + token_hex(8) for n in tools}
        doc = draft(
            tools,
            connection_id="native",
            selections=aliases,
            toolset_id="temporary",
            title="Fixture",
            description="Synthetic navigation",
            provider="fixture",
            version="1",
            environment_id=None,
        )
        doc.update(
            metadata=dict(provider_id="p" + token_hex(5)),
            connections=dict(native=connection),
        )
        (root / "tools.json").write_text(json.dumps(doc))
        config = root / "gateway.json"
        config.write_text(
            json.dumps(
                dict(limits=dict(cache_path=None), toolset_sources=["tools.json"])
            )
        )
        gateway = create_server(Gateway.from_file(config))
        async with serve(
            root,
            BearerMiddleware(gateway.streamable_http_app(), token, manager),
            adapter,
        ) as connect:
            client = connect("reader.json", token)
            endpoint = json.loads((root / "reader.json").read_text())[
                "url"
            ].removesuffix("/mcp")
            assert await count_keys(client, "live_production") == (
                "environment_mismatch",
                None,
            )
            assert count == 0
            assert await count_keys(client, "synthetic") == ("ok", total)
            assert count == 1
            async with httpx.AsyncClient(
                base_url=endpoint,
                trust_env=False,
                headers={"Authorization": "Bearer " + manager},
            ) as http:
                for enabled in (False, True):
                    response = await http.post(
                        "/admin/toolsets",
                        json=dict(
                            action="set_activation",
                            tool_name=aliases["execute_data_query"],
                            enabled=enabled,
                        ),
                    )
                    response.raise_for_status()
                    if not enabled:
                        assert await count_keys(client, "synthetic") == (
                            "no_unique_authorized_path",
                            None,
                        )
                        assert count == 1
                    else:
                        assert await count_keys(client, "synthetic") == ("ok", total)
                        assert count == 2
    return dict(
        scope="synthetic_randomized_navigation",
        model_called=False,
        renamed_tools=len(aliases),
        matched_counts=count,
        environment_stop=True,
        missing_execution_stop=True,
        restored_execution=True,
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions for acceptance")
    with TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        print(json.dumps(asyncio.run(run(Path(folder), patch)), indent=2))
