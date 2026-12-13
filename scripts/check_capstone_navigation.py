"""Exercise a synthetic query from the authorized catalog, without public tool names."""

import asyncio
from contextlib import AsyncExitStack, closing
from copy import deepcopy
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
from scripts.capstone_role_routes import (
    QUERY_ROLES,
    catalog_recovery_call,
    path_from_catalog,
    query_route,
    table_recovery_call,
    field_recovery_call,
    preflight_recovery_call,
)
from scripts.capstone_aggregate_check import complete_rows
from scripts.capstone_query_plan import check_plan
from scripts.capstone_metadata import EvidenceRevision
from scripts.check_capstone_catalog import catalog_receipt, fingerprint
from scripts.check_capstone_sources import (
    catalog_mismatch,
    check_sources,
    description_keys,
    identity,
    policy_mismatch,
    select_target,
)


def key_count_request(schema):
    keys = schema.get("primary_key")
    if (
        not isinstance(keys, list)
        or len(keys) != 1
        or not isinstance(keys[0], str)
        or not keys[0].strip()
    ):
        return None
    return dict(
        table=schema["table_ref"],
        aggregates=[
            {
                "op": "count_distinct",
                "field": "t." + keys[0],
                "as": "n",
            }
        ],
        limit=1,
    )


async def count_keys(
    client, expected, *, baseline=None, source_sha256=None, service_sha256=None
):
    catalog = await client.prepare()
    target = None
    if baseline is not None or source_sha256 is not None or service_sha256 is not None:
        if baseline is None or not source_sha256:
            return "incomplete_target", None
        status, target = select_target(
            catalog, expected, baseline, source_sha256, service_sha256
        )
        if target is None:
            return status, None
    status, route = await query_route(
        client, catalog, target[0] if target else None, baseline=baseline
    )
    if not route:
        return status, None
    description, search, describe, prepare, execute = route
    reply = await client.call(description, {}, catalog)
    source, service, environment = identity(reply)
    if environment != expected:
        return "environment_mismatch", None
    if target and (fingerprint(service), fingerprint(source)) != target[1:]:
        return "target_identity_changed", None
    if target and (mismatch := policy_mismatch(baseline, target[0], reply)):
        return mismatch, None
    constraints = reply["structuredContent"]["data"].get("read_constraints")
    if not constraints:
        return "read_constraints_unavailable", None
    if reply["structuredContent"]["data"].get("source_revision_mode") != "sqlite-v1":
        return "source_revision_unavailable", None
    initial_view = catalog_receipt(catalog)
    pin = EvidenceRevision()

    class EvidenceStop(Exception):
        """Discard the count on any missing or contradictory evidence."""

    async def call(key, **args):
        args.update(pin.guard())
        result = await client.call(key, dict(args, **constraints), catalog)
        packet = result.get("structuredContent")
        if result.get("isError") or not isinstance(packet, dict):
            raise EvidenceStop("tool_call_failed")
        origin = packet.get("provenance")
        if not isinstance(origin, dict) or (
            origin.get("source_instance"),
            origin.get("service_instance"),
            origin.get("data_environment"),
            origin.get("driver"),
        ) != (source, service, environment, "sqlite"):
            raise EvidenceStop("target_identity_changed")
        if packet.get("status") != "ok":
            reason = (packet.get("error") or {}).get("reason")
            if reason in (
                "source_revision_mismatch",
                "source_revision_unavailable",
                "source_changed",
            ):
                raise EvidenceStop(reason)
            raise EvidenceStop("tool_call_failed")
        data = packet.get("data")
        if not isinstance(data, dict):
            raise EvidenceStop("incomplete_execution_evidence")
        current = data.get("source_revision")
        if not isinstance(current, str) or not current:
            raise EvidenceStop("source_revision_unavailable")
        try:
            pin.observe(data)
        except ValueError:
            raise EvidenceStop("source_revision_mismatch") from None
        return data

    async def check_view():
        if reason := catalog_mismatch(
            catalog_receipt(await client.prepare()), initial_view
        ):
            raise EvidenceStop(reason)

    try:
        page = await call(search, limit=2)
        if (
            page.get("next_offset", False) is not None
            or not isinstance(page.get("tables"), list)
            or len(page["tables"]) != 1
            or type(page.get("total")) is not int
            or page["total"] != 1
        ):
            return "table_not_unique", None
        table = page["tables"][0]
        if (
            not isinstance(table, dict)
            or not isinstance(table.get("table_ref"), str)
            or not table["table_ref"].strip()
        ):
            return "table_mismatch", None
        if table.get("readable") is not True:
            return "table_unreadable", None
        schema = await call(describe, table=table["table_ref"])
        if (
            schema.get("table_ref") != table["table_ref"]
            or schema.get("readable") is not True
        ):
            return "table_mismatch", None
        request = key_count_request(schema)
        if request is None:
            return "no_single_key", None
        columns = schema.get("columns")
        if not isinstance(columns, list) or not all(
            isinstance(c, dict) and isinstance(c.get("name"), str) and c["name"].strip()
            for c in columns
        ):
            return "invalid_schema", None
        names = [c["name"] for c in columns]
        if schema["primary_key"][0] not in names or len(
            set(n.casefold() for n in names)
        ) != len(names):
            return "invalid_schema", None
        plan = await call(prepare, request=request)
        if reason := check_plan(schema, request, plan):
            return reason, None
        if plan["scan_risk"] == "high":
            return "execution_risk", None
        await check_view()
        result = await call(
            execute, request=request, expected_query_ref=plan["query_ref"]
        )
        rows = complete_rows(result, plan)
        if (
            not rows
            or len(rows) != 1
            or type(rows[0]["n"]) is not int
            or rows[0]["n"] < 0
        ):
            return "incomplete_execution_evidence", None
        await check_view()
        return "ok", rows[0]["n"]
    except EvidenceStop as stop:
        return str(stop), None


async def verify_reference(url, token, provider, source_digest, change_source):
    """Measure the standalone client against the same randomized HTTP fixture."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from scripts.progressive_mcp_client import ProgressiveClient

    methods = []

    class Session(ClientSession):
        async def send_request(self, request, *args, **kwargs):
            methods.append(request.root.method)
            return await super().send_request(request, *args, **kwargs)

    async with (
        httpx.AsyncClient(
            headers={"Authorization": "Bearer " + token}, trust_env=False
        ) as http,
        streamable_http_client(url, http_client=http) as (reader, writer, _),
        Session(reader, writer) as session,
    ):
        client = ProgressiveClient(session, await session.initialize())
        sources = await client.find_tools(
            discovery_role="source-description/1", limit=1
        )
        assert len(sources) == 2
        path = await client.read_path(provider, QUERY_ROLES)
        assert len(client.cache) == len(path) == 5
        assert methods.count("resources/read") == 2 + len(path) + 1
        description = await client.call(path[0], {})
        packet = description.structuredContent
        source, _, label = identity(
            dict(structuredContent=packet, isError=description.isError)
        )
        assert fingerprint(source) == source_digest and label == "synthetic"
        result = await client.call(
            path[1], dict(limit=2, **packet["data"]["read_constraints"])
        )
        assert not result.isError and result.structuredContent["status"] == "ok"
        assert len(result.structuredContent["data"]["tables"]) == 1
        assert packet["data"]["require_query_ref"] is True
        table = result.structuredContent["data"]["tables"][0]["table_ref"]
        guards = dict(
            expected_source_revision=result.structuredContent["data"][
                "source_revision"
            ],
            **packet["data"]["read_constraints"],
        )
        unknown = await client.call(
            path[2], dict(table="absent." + table.split(".", 1)[1], **guards)
        )
        assert not unknown.isError and unknown.structuredContent["status"] == "error"
        scope = unknown.structuredContent["error"]["scope"]
        assert scope["path"] == "/table" and scope["executed"] is False
        assert "suggestion" not in scope and scope["correctable"] is False
        assert scope["next_action"]["arguments"] == {"refresh": True}
        assert (unknown.meta or {}).get("data-gateway/recovery-tool") == {
            "operation_role": "table-search/1",
            "name": path[1]["name"],
        }
        refreshed = await client.call(path[1], dict(refresh=True, **guards))
        assert (
            not refreshed.isError
            and refreshed.structuredContent["data"]["tables"]
            == result.structuredContent["data"]["tables"]
        )
        invalid = await client.call(
            path[3], dict(request=dict(table=table, columns=["t.REMOVED"]), **guards)
        )
        assert not invalid.isError and invalid.structuredContent["status"] == "error"
        scope = invalid.structuredContent["error"]["scope"]
        assert scope["executed"] is False and scope["path"] == "/request/columns/0"
        assert scope["next_action"]["arguments"] == {"table": table}
        hint = (invalid.meta or {}).get("data-gateway/recovery-tool")
        assert hint == {
            "operation_role": "table-description/1",
            "name": path[2]["name"],
        }, hint
        assert scope["next_action"]["tool"] != hint["name"]
        recovered = await client.call(path[2], dict(table=table, **guards))
        assert not recovered.isError and recovered.structuredContent["status"] == "ok"
        schema = recovered.structuredContent["data"]
        assert (
            schema["table_ref"] == table
            and schema["source_revision"] == guards["expected_source_revision"]
        )
        assert len(schema["primary_key"]) == 1
        change_source()
        stale = await client.call(
            path[2],
            dict(
                table=table,
                expected_source_revision=result.structuredContent["data"][
                    "source_revision"
                ],
                **packet["data"]["read_constraints"],
            ),
        )
        assert not stale.isError
        refused = stale.structuredContent
        assert refused["status"] == "error" and refused["data"] == {}
        assert refused["error"]["reason"] == "source_revision_mismatch"
        assert refused["error"]["scope"]["next_action"] == "restart_evidence"
        assert refused["error"]["scope"]["executed"] is False
        from jsonschema.exceptions import ValidationError

        args = dict(
            request=dict(
                table=table, aggregates=[{"op": "count", "field": "*", "as": "n"}]
            ),
            **packet["data"]["read_constraints"],
        )
        with pytest.raises(ValidationError, match="expected_query_ref"):
            await client.call(path[-1], args)
        assert methods.count("tools/call") == 7
        missing = await client.call(path[-1], dict(args, expected_query_ref=" "))
        assert not missing.isError
        rejected = missing.structuredContent
        assert rejected["status"] == "error" and rejected["data"] == {}
        assert rejected["error"]["reason"] == "query_ref_required"
        assert rejected["error"]["scope"]["executed"] is False
        assert rejected["error"]["scope"]["source_accessed"] is False
        assert (missing.meta or {}).get("data-gateway/recovery-tool") == {
            "name": path[3]["name"],
            "operation_role": "query-preflight/1",
        }
        assert methods.count("tools/call") == 8 and "tools/list" not in methods
        assert methods.count("resources/read") == 8
        return dict(
            renamed_table_recovery=True,
            stale_revision_stopped=True,
            missing_query_ref_stopped=True,
            wrong_schema_rediscovered=True,
            exact_contracts=len(client.cache),
            resource_reads=methods.count("resources/read"),
            tools_list=methods.count("tools/list"),
            tool_calls=methods.count("tools/call"),
        )


async def verify_adapter_recovery(
    client, http, provider, source_digest, reads, sessions, total
):
    """Verify corrected execution, then prevent reuse of the hint after withdrawal."""
    from capstone_agent.data_gateway_mcp import GatewayError

    catalog = await client.prepare()
    status, route = await query_route(client, catalog, provider)
    assert status == "ok"
    description, search, describe, prepare, execute = route
    info = await client.call(description, {}, catalog)
    source, service, environment = identity(info)
    assert fingerprint(source) == source_digest and environment == "synthetic"
    constraints = info["structuredContent"]["data"]["read_constraints"]

    async def read(key, args):
        reply = await client.call(key, args, catalog)
        packet = reply["structuredContent"]
        assert not reply.get("isError") and packet["status"] == "ok"
        origin = packet["provenance"]
        assert (
            origin["source_instance"],
            origin["service_instance"],
            origin["data_environment"],
        ) == (source, service, environment)
        data = packet["data"]
        if "expected_source_revision" in args:
            assert data["source_revision"] == args["expected_source_revision"]
        return data

    page = await read(search, dict(limit=2, **constraints))
    (item,) = page["tables"]
    assert item["readable"] and page["next_offset"] is None
    table = item["table_ref"]
    guards = dict(expected_source_revision=page["source_revision"], **constraints)
    old_request = key_count_request(dict(table_ref=table, primary_key=["REMOVED"]))
    invalid = dict(request=old_request, **guards)
    refusal = await client.call(prepare, invalid, catalog)
    planned = table_recovery_call(catalog, route, refusal, table=table, guards=guards)
    assert planned == (describe, dict(table=table, **guards)), refusal.get("_meta")
    key, arguments = planned
    before = len(reads)
    data = await read(key, arguments)
    assert data["table_ref"] == table and data["readable"]
    assert len(reads) == before + 1 and reads[-1] == source and sessions
    corrected = key_count_request(data)
    assert corrected is not None and corrected != old_request
    # Exercise a rejected field binding against a randomized provider. The
    # only recovery step is a metadata read with the original local clues.
    stale = dict(corrected, expected_field_context_sha256="0" * 64)
    terms = [data["primary_key"][0]]
    stale_reply = await client.call(prepare, dict(request=stale, **guards), catalog)
    assert (
        stale_reply["structuredContent"]["error"]["reason"] == "field_context_changed"
    )
    retry = field_recovery_call(
        catalog, route, stale_reply, request=stale, guards=guards, numeric_terms=terms
    )
    assert retry == (describe, dict(table=table, numeric_terms=terms, **guards))
    assert (
        field_recovery_call(catalog, route, stale_reply, request=stale, guards=guards)
        is None
    )
    assert (
        preflight_recovery_call(
            catalog, route, stale_reply, request=stale, guards=guards
        )
        is None
    )
    fresh = await read(*retry)
    assert (
        fresh["table_ref"] == table
        and fresh["field_context_sha256"] != stale["expected_field_context_sha256"]
    )
    assert fresh["field_matches"]["numeric"]["status"] == "primary_key"
    # Continue the independent key-count check, never an inferred measure.
    plan = await read(prepare, dict(request=corrected, **guards))
    assert check_plan(data, corrected, plan) is None
    assert plan["execution_allowed"] is True and plan["scan_risk"] != "high"
    result = await read(
        execute, dict(request=corrected, expected_query_ref=plan["query_ref"], **guards)
    )
    assert result["query_executed"] and result["query_ref"] == plan["query_ref"]
    assert result["whole_result_returned"] and not result["truncated"]
    assert complete_rows(result, plan) == [{"n": total}]
    published = catalog["tools"][key]["name"]

    async def activate(enabled, target=published):
        response = await http.post(
            "/admin/toolsets",
            json=dict(action="set_activation", tool_name=target, enabled=enabled),
        )
        response.raise_for_status()

    wrong_table = "absent." + table.split(".", 1)[1]
    wrong_args = dict(table=wrong_table, **guards)
    unknown = await client.call(describe, wrong_args, catalog)
    lookup = await catalog_recovery_call(
        client, catalog, route, unknown, table=wrong_table, guards=guards
    )
    assert lookup == (search, dict(refresh=True, **guards))
    assert (await read(*lookup))["tables"] == page["tables"]
    search_name = catalog["tools"][search]["name"]
    await activate(False, search_name)
    try:
        hidden = await client.prepare()
        assert search not in hidden["tools"]
        assert (
            await catalog_recovery_call(
                client, hidden, route, unknown, table=wrong_table, guards=guards
            )
            is None
        )
        refused = await client.call(describe, wrong_args, hidden)
        assert (
            refused["structuredContent"]["error"]
            == unknown["structuredContent"]["error"]
        )
        assert "data-gateway/recovery-tool" not in (refused.get("_meta") or {})
    finally:
        await activate(True, search_name)
    catalog = await client.prepare()
    assert path_from_catalog(catalog, provider) == route

    # Direct discovery of a randomized execution name must lead back to this
    # connection's current preflight only, even with a second provider present.
    def companions(view, key):
        return view["tools"][key]["progressive"]["capability"]["semantics"][
            "companion_tools"
        ]

    preflight_name = catalog["tools"][prepare]["name"]
    source_name = catalog["tools"][description]["name"]
    assert companions(catalog, execute) == [preflight_name, source_name]
    before = len(reads)
    opened = len(sessions)
    missing_args = dict(request=corrected, **guards)
    missing = await client.call(
        execute, dict(missing_args, expected_query_ref=" "), catalog
    )
    assert missing["structuredContent"]["error"]["reason"] == "query_ref_required"
    assert missing["_meta"]["data-gateway/recovery-tool"] == dict(
        name=preflight_name, operation_role="query-preflight/1"
    )
    assert len(reads) == before and len(sessions) == opened
    assert preflight_recovery_call(
        await client.prepare(), route, missing, request=corrected, guards=guards
    ) == (prepare, missing_args)
    await activate(False, preflight_name)
    try:
        withdrawn = await client.prepare()
        assert companions(withdrawn, execute) == [source_name]
        assert prepare not in withdrawn["tools"]
        assert (
            preflight_recovery_call(
                withdrawn, route, missing, request=corrected, guards=guards
            )
            is None
        )
        offline = await client.call(
            execute, dict(missing_args, expected_query_ref=" "), withdrawn
        )
        assert offline["structuredContent"]["error"]["reason"] == "query_ref_required"
        assert "data-gateway/recovery-tool" not in (offline.get("_meta") or {})
        assert (await query_route(client, withdrawn, provider))[1] is None
        assert len(reads) == before and len(sessions) == opened
    finally:
        await activate(True, preflight_name)
    restored_preflight = await client.prepare()
    assert companions(restored_preflight, execute) == [preflight_name, source_name]
    await activate(False)
    try:
        before = len(reads)
        opened = len(sessions)
        with pytest.raises(GatewayError, match="gateway_publication_changed"):
            await client.call(key, arguments, catalog)
        restricted = await client.prepare()
        assert (
            table_recovery_call(restricted, route, refusal, table=table, guards=guards)
            is None
        )
        assert not any(
            tool["name"] == published for tool in restricted["tools"].values()
        )
        assert len(reads) == before and len(sessions) == opened
    finally:
        await activate(True)
    restored = await client.prepare()
    status, new_route = await query_route(client, restored, provider)
    assert status == "ok" and restored["tools"][new_route[2]]["name"] == published
    return dict(
        renamed_schema_read=True,
        withdrawn_search_blocked=True,
        corrected_key_count_verified=True,
        guarded_field_rediscovery=True,
        stale_hint_blocked=True,
        offline_source_reads=0,
        rediscovered=True,
    )


async def run(root, patch):
    from capstone_agent import data_gateway_mcp as adapter
    from scripts.check_capstone_services import NativeCallAudit
    from epri_query.server import create_app
    from epri_query.database.backend import DatabaseBackend
    from epri_query.database.drivers import SQLiteDriver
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
    reads = []
    describe_table = DatabaseBackend.describe_table

    def observed_read(backend, *args, **kwargs):
        reads.append(backend.source_id)
        return describe_table(backend, *args, **kwargs)

    patch.setattr(DatabaseBackend, "describe_table", observed_read)
    sessions = []
    original_session = SQLiteDriver.session

    def observed_session(driver, *args, **kwargs):
        sessions.append(driver.data_path)
        return original_session(driver, *args, **kwargs)

    patch.setattr(SQLiteDriver, "session", observed_session)
    async with AsyncExitStack() as stack:
        registrations = []
        targets = []
        published_names = set()
        bindings = {}
        providers = []
        for index in range(2):
            name = f"native{index}"
            source_id = token_hex(8)
            provider_id = "p" + token_hex(5)
            providers.append(provider_id)
            database = db
            if index:
                database = root / "other.db"
                with closing(sqlite3.connect(database)) as conn, conn:
                    conn.execute(f"CREATE TABLE {table} ({column} INTEGER PRIMARY KEY)")
                    conn.execute(f"INSERT INTO {table} VALUES (42)")
            app, _ = create_app(
                dict(
                    driver="sqlite",
                    data_path=str(database),
                    source_id=source_id,
                    instance_id=token_hex(8),
                    data_environment="synthetic",
                    require_query_ref=True,
                    schemas=["main"],
                    allowed_tables=["main." + table],
                ),
                upstream,
            )
            make = await stack.enter_async_context(serve(root, app, adapter))
            make(name + ".json", upstream)
            connection = dict(
                kind="mcp",
                url=json.loads((root / (name + ".json")).read_text())["url"],
                environment_id=None,
                headers_env={"Authorization": "MCP_AUTH_NAVIGATION"},
            )
            tools = await discover(connection)
            aliases = {n: "entry_" + token_hex(8) for n in tools}
            published_names.update(aliases.values())
            bindings.update(
                {(provider_id, alias): native for native, alias in aliases.items()}
            )
            doc = draft(
                tools,
                connection_id=name,
                selections=aliases,
                toolset_id=name,
                title="Fixture",
                description="Synthetic navigation",
                provider=provider_id,
                version="1",
                environment_id=None,
            )
            doc.update(
                metadata=dict(provider_id=provider_id), connections={name: connection}
            )
            filename = name + "-tools.json"
            (root / filename).write_text(json.dumps(doc))
            registrations.append(filename)
            targets.append((fingerprint(source_id), aliases["execute_data_query"]))
        config = root / "gateway.json"
        config.write_text(
            json.dumps(
                dict(limits=dict(cache_path=None), toolset_sources=registrations)
            )
        )
        gateway = create_server(Gateway.from_file(config))
        async with serve(
            root,
            BearerMiddleware(gateway.streamable_http_app(), token, manager),
            adapter,
        ) as connect:
            client = connect("reader.json", token)
            business_calls = []
            audit = NativeCallAudit(client.call, bindings)

            async def observe(key, arguments, catalog):
                if key not in description_keys(catalog).values():
                    business_calls.append(
                        catalog["tools"][key]["progressive"]["provider_id"]
                    )
                return await audit.call(key, arguments, catalog)

            patch.setattr(client, "call", observe)
            endpoint = json.loads((root / "reader.json").read_text())[
                "url"
            ].removesuffix("/mcp")
            assert await count_keys(client, "synthetic") == (
                "no_unique_authorized_path",
                None,
            )
            baseline = await check_sources(client, "synthetic")
            assert not baseline["stop_reason"] and baseline["distinct_source_ids"] == 2
            selected = dict(baseline=baseline, source_sha256=targets[0][0])
            assert await count_keys(
                client, "synthetic", baseline=baseline, source_sha256="0" * 64
            ) == ("target_unavailable", None)
            replaced = deepcopy(baseline)
            for row in replaced["descriptions"]:
                row["service_sha256"] = "0" * 64
            assert await count_keys(
                client, "synthetic", baseline=replaced, source_sha256=targets[0][0]
            ) == ("target_identity_changed", None)
            assert count == 0 and not business_calls
            assert await count_keys(client, "synthetic", **selected) == ("ok", total)
            assert await count_keys(
                client, "synthetic", baseline=baseline, source_sha256=targets[1][0]
            ) == ("ok", 1)
            assert count == 2 and len(business_calls) == 8
            assert len(set(business_calls[:4])) == len(set(business_calls[4:])) == 1
            assert business_calls[0] != business_calls[4]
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
                            tool_name=targets[0][1],
                            enabled=enabled,
                        ),
                    )
                    response.raise_for_status()
                    if not enabled:
                        assert await count_keys(client, "synthetic", **selected) == (
                            "contracts_mismatch",
                            None,
                        )
                        assert await count_keys(client, "live_production") == (
                            "environment_mismatch",
                            None,
                        )
                        current = await check_sources(client, "synthetic")
                        assert await count_keys(
                            client,
                            "synthetic",
                            baseline=current,
                            source_sha256=targets[0][0],
                        ) == ("no_unique_authorized_path", None)
                        assert count == 2 and len(business_calls) == 8
                    else:
                        current = await check_sources(client, "synthetic")
                        assert await count_keys(
                            client,
                            "synthetic",
                            baseline=current,
                            source_sha256=targets[0][0],
                        ) == ("ok", total)
                        assert count == 3 and business_calls[8:] == business_calls[:4]

                initial_counts = count
                recovery = await verify_adapter_recovery(
                    connect("recovery.json", token),
                    http,
                    providers[0],
                    targets[0][0],
                    reads,
                    sessions,
                    total,
                )

            def change_source():
                with closing(sqlite3.connect(db)) as writer, writer:
                    writer.execute(f"INSERT INTO {table} VALUES (?)", (total,))

            reference = await verify_reference(
                endpoint + "/mcp", token, providers[0], targets[0][0], change_source
            )
            assert count == initial_counts + 1
    return dict(
        scope="synthetic_randomized_navigation",
        execution=audit.verify_file(root / "events.jsonl"),
        reference_client=reference,
        adapter_recovery=recovery,
        model_called=False,
        renamed_tools=len(published_names),
        distinct_query_sources=baseline["distinct_source_ids"],
        ambiguous_route_stop=True,
        changed_identity_stop=True,
        business_calls=len(business_calls),
        stale_catalog_stop=True,
        matched_counts=initial_counts,
        environment_stop=True,
        verified_read_constraints=True,
        missing_execution_stop=True,
        restored_execution=True,
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions for acceptance")
    with TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        print(json.dumps(asyncio.run(run(Path(folder), patch)), indent=2))
