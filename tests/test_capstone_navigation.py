import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from scripts.capstone_role_routes import path_from_catalog, query_route


def chain(provider, count=5):
    names = [f"{provider}-{i}" for i in range(count)]
    tools = {}
    for i, name in enumerate(names):
        semantics = dict(companion_tools=names[i + 1 : i + 2])
        if i:
            semantics["operation_role"] = [
                "table-search/1",
                "table-description/1",
                "query-preflight/1",
                "query-execution/1",
            ][i - 1]
        if i == 0:
            semantics["exploration"] = dict(role="source-description/1", arguments={})
        tools["key-" + name] = dict(
            name=name,
            annotations=dict(
                readOnlyHint=True, destructiveHint=False, openWorldHint=False
            ),
            progressive=dict(
                provider_id=provider, capability=dict(semantics=semantics)
            ),
        )
    return tools


def test_select_unique_route_with_a_second_directory_service():
    tools = chain("source")
    catalog = dict(tools={**tools, **chain("directory", 3)})
    assert path_from_catalog(catalog) == list(tools)
    catalog["tools"].update(chain("other"))
    assert path_from_catalog(catalog) is None


@pytest.mark.parametrize(
    "case", ["disabled", "cycle", "ambiguous", "cross_provider", "truncated"]
)
def test_incomplete_or_ambiguous_route_stops_before_contract_calls(case):
    tools = chain("source")
    last = tools["key-source-3"]["progressive"]["capability"]
    if case == "disabled":
        tools.pop("key-source-4")
    elif case == "cycle":
        last["semantics"]["companion_tools"] = ["source-1"]
    elif case == "ambiguous":
        tools.update(chain("other"))
    elif case == "cross_provider":
        tools["key-source-4"]["progressive"]["provider_id"] = "other"
    else:
        last["truncated_fields"] = ["companion_tools"]
    client = SimpleNamespace(exact_contracts=AsyncMock())
    assert asyncio.run(query_route(client, dict(tools=tools))) == (
        "no_unique_authorized_path",
        None,
    )
    client.exact_contracts.assert_not_called()


@pytest.mark.parametrize(
    "available, failure",
    [
        (True, None),
        (False, None),
        (True, "source_revision_mismatch"),
        (True, "source_revision_unavailable"),
        *(
            (True, case)
            for case in (
                "wrong_request",
                "wrong_schema",
                "denied",
                "high",
                "wrong_result",
                "invalid_count",
                "revoked_before",
                "revoked_after",
            )
        ),
    ],
)
def test_each_business_step_reuses_only_verified_constraints(
    monkeypatch, available, failure
):
    from scripts import check_capstone_navigation as navigation
    from scripts.check_capstone_catalog import fingerprint

    route = ["entry", "search", "schema", "plan", "execute"]
    monkeypatch.setattr(
        navigation, "query_route", AsyncMock(return_value=("ok", route))
    )
    origin = dict(
        source_instance="来源",
        service_instance="服务",
        data_environment="synthetic",
        driver="sqlite",
    )
    constraints = dict(
        expected_data_environment="synthetic",
        expected_source_sha256=fingerprint("来源"),
        expected_service_sha256=fingerprint("服务"),
    )
    description = dict(
        **origin,
        environment_basis="service_configuration",
        read_only_api=True,
        source_revision_mode="sqlite-v1",
    )
    if available:
        description["read_constraints"] = constraints
    from test_capstone_catalog import catalog
    from copy import deepcopy

    view = catalog()
    changed = deepcopy(view)
    changed["progressive"]["access_view_id"] = "revoked"
    revision = "sqlite-v1:" + "3" * 64
    schema = dict(
        table_ref="table", readable=True, primary_key=["id"], columns=[dict(name="id")]
    )
    request = navigation.key_count_request(schema)
    plan = dict(
        execution_allowed=True,
        query_executed=False,
        query_ref="a" * 64,
        execution_plan=dict(data_query_executed=False),
        business_semantics_verified=False,
        request_sha256=fingerprint(request),
        outputs=["n"],
        limit=1,
        scan_risk="unknown",
        tables=[
            dict(
                alias="t",
                table_ref="table",
                primary_key=["id"],
                schema_sha256=fingerprint([schema["columns"], ["id"]]),
            )
        ],
    )
    executed = dict(
        plan,
        query_executed=True,
        whole_result_returned=True,
        truncated=False,
        returned_rows=1,
        rows=[dict(n=3)],
    )
    if failure == "wrong_request":
        plan["request_sha256"] = "0" * 64
    elif failure == "wrong_schema":
        plan["tables"][0]["schema_sha256"] = "0" * 64
    elif failure == "denied":
        plan["execution_allowed"] = False
    elif failure == "high":
        plan["scan_risk"] = "high"
    elif failure == "wrong_result":
        executed["query_ref"] = "0" * 64
    elif failure == "invalid_count":
        executed["rows"] = [dict(n=True)]
    rows = [
        description,
        dict(
            next_offset=None, total=1, tables=[dict(table_ref="table", readable=True)]
        ),
        schema,
        plan,
        executed,
    ]
    client = SimpleNamespace(
        prepare=AsyncMock(
            side_effect=[
                view,
                changed if failure == "revoked_before" else view,
                changed if failure == "revoked_after" else view,
            ]
        ),
        call=AsyncMock(
            side_effect=[
                dict(
                    structuredContent=dict(
                        status="ok",
                        provenance=origin,
                        data=dict(data, source_revision=revision),
                    )
                )
                for data in rows
            ]
        ),
    )
    if failure in ("source_revision_mismatch", "source_revision_unavailable"):
        client.call.side_effect = [
            dict(
                structuredContent=dict(status="ok", provenance=origin, data=description)
            ),
            dict(
                structuredContent=dict(
                    status="ok",
                    provenance=origin,
                    data=dict(rows[1], source_revision=revision),
                )
            ),
            dict(
                structuredContent=dict(
                    status="error",
                    provenance=origin,
                    data={},
                    error=dict(reason=failure),
                )
            ),
        ]
    result = asyncio.run(navigation.count_keys(client, "synthetic"))
    calls = client.call.await_args_list
    assert calls[0].args[1] == {}
    stops = {
        "wrong_request": ("preflight_evidence_mismatch", 4),
        "wrong_schema": ("preflight_schema_mismatch", 4),
        "denied": ("execution_risk", 4),
        "high": ("execution_risk", 4),
        "wrong_result": ("incomplete_execution_evidence", 5),
        "invalid_count": ("incomplete_execution_evidence", 5),
        "revoked_before": ("access_view_mismatch", 4),
        "revoked_after": ("access_view_mismatch", 5),
    }
    if failure in stops:
        reason, count = stops[failure]
        assert result == (reason, None)
        assert len(calls) == count
        return
    if failure:
        assert result == (failure, None)
        assert len(calls) == 3
        assert calls[-1].args[1]["expected_source_revision"] == revision
        return
    if not available:
        assert result == ("read_constraints_unavailable", None)
        assert len(calls) == 1
        return
    assert result == ("ok", 3)
    assert [call.args[0] for call in calls] == route
    assert "expected_source_revision" not in calls[1].args[1]
    for call in calls[2:]:
        assert call.args[1]["expected_source_revision"] == revision
    for call in calls[1:]:
        assert constraints.items() <= call.args[1].items()


@pytest.mark.parametrize(
    "selection",
    [{"baseline": {}}, {"source_sha256": "0" * 64}, {"service_sha256": "0" * 64}],
)
def test_incomplete_selection_never_falls_back_to_only_route(selection):
    from scripts.check_capstone_navigation import count_keys

    client = SimpleNamespace(
        prepare=AsyncMock(return_value=dict(tools=chain("single"))),
        exact_contracts=AsyncMock(),
        call=AsyncMock(),
    )
    assert asyncio.run(count_keys(client, "synthetic", **selection)) == (
        "incomplete_target",
        None,
    )
    client.exact_contracts.assert_not_called()
    client.call.assert_not_called()


@pytest.mark.parametrize("role", [None, "query-execution/1", "query-preflight/2"])
def test_chain_length_cannot_substitute_for_declared_role(role):
    tools = chain("source")
    tools["key-source-3"]["progressive"]["capability"]["semantics"][
        "operation_role"
    ] = role
    assert path_from_catalog(dict(tools=tools)) is None


@pytest.mark.parametrize(
    "change,expected",
    [
        ("optional", "ok"),
        ("required", "unsupported_contract"),
        ("entry_arg", "unsupported_contract"),
        ("no_revision", "unsupported_contract"),
        ("unsafe", "unsafe_tool"),
    ],
)
def test_roles_do_not_replace_contract_and_effect_checks(change, expected):
    tools = chain("source")
    contracts = {}
    for key, fields in zip(
        tools,
        [[], ["limit"], ["table"], ["request"], ["request", "expected_query_ref"]],
        strict=True,
    ):
        if fields:
            fields.extend(
                [
                    "expected_data_environment",
                    "expected_source_sha256",
                    "expected_service_sha256",
                    "expected_source_revision",
                ]
            )
        contracts[key] = dict(
            inputSchema={"type": "object", "properties": {name: {} for name in fields}},
            annotations=dict(tools[key]["annotations"]),
        )
    schema = contracts["key-source-1"]["inputSchema"]
    schema["properties"]["additional_option"] = {}
    if change == "required":
        schema["required"] = ["additional_option"]
    if change == "no_revision":
        del contracts["key-source-2"]["inputSchema"]["properties"][
            "expected_source_revision"
        ]
    if change == "entry_arg":
        contracts["key-source-0"]["inputSchema"]["properties"]["limit"] = {}
    if change == "unsafe":
        contracts["key-source-4"]["annotations"]["readOnlyHint"] = False
    client = SimpleNamespace(exact_contracts=AsyncMock(return_value=contracts))
    assert asyncio.run(query_route(client, dict(tools=tools)))[0] == expected


@pytest.mark.parametrize(
    "change",
    [
        "ok",
        "other_provider",
        "wrong_role",
        "missing_hint",
        "unknown_origin",
        "wrong_service",
        "extra_guard",
        "wrong_table",
        "injected_parameter",
        "executed",
        "transport",
        "unpublished",
    ],
)
def test_recovery_only_uses_verified_route_and_original_arguments(change):
    from scripts.capstone_role_routes import table_recovery_call
    from scripts.check_capstone_catalog import fingerprint

    tools = chain("selected")
    route = list(tools)
    tools.update(chain("other"))
    catalog = {"tools": tools}
    hint = {"name": "selected-2", "operation_role": "table-description/1"}
    guards = dict(
        expected_data_environment="synthetic",
        expected_source_sha256=fingerprint("db"),
        expected_service_sha256=fingerprint("first"),
        expected_source_revision="pin",
    )
    origin = dict(
        source_instance="db", service_instance="first", data_environment="synthetic"
    )
    action = dict(tool="native_name", arguments={"table": "main.detail"})
    scope = dict(executed=False, next_action=action)
    reply = dict(
        _meta={"data-gateway/recovery-tool": hint},
        structuredContent=dict(
            status="error",
            data={},
            provenance=origin,
            error=dict(reason="invalid_request", scope=scope),
        ),
    )
    if change == "other_provider":
        hint["name"] = "other-2"
    elif change == "wrong_role":
        hint["operation_role"] = "query-execution/1"
    elif change == "missing_hint":
        del reply["_meta"]
    elif change == "unknown_origin":
        origin["data_environment"] = guards["expected_data_environment"] = "unknown"
    elif change == "wrong_service":
        origin["service_instance"] = "second"
    elif change == "extra_guard":
        guards["request"] = {}
    elif change == "wrong_table":
        action["arguments"]["table"] = "main.foreign"
    elif change == "injected_parameter":
        action["arguments"]["expected_source_revision"] = "replacement"
    elif change == "executed":
        scope["executed"] = True
    elif change == "transport":
        reply["isError"] = True
    elif change == "unpublished":
        del tools[route[2]]
    result = table_recovery_call(
        catalog, route, reply, table="main.detail", guards=guards
    )
    if change == "ok":
        assert result == (route[2], dict(table="main.detail", **guards))
    else:
        assert result is None


@pytest.mark.parametrize("keys", [[], ["a", "b"], "a", None, [None], [" "]])
def test_recovery_does_not_pick_an_arbitrary_key(keys):
    from scripts.check_capstone_navigation import key_count_request

    assert key_count_request(dict(table_ref="main.detail", primary_key=keys)) is None


@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "stale",
        "wrong_source",
        "other_provider",
        "unlinked",
        "truncated",
        "accessed",
        "executed",
        "unpublished",
        "extra_guard",
    ],
)
def test_preflight_recovery_requires_current_link_and_source(change):
    from scripts.capstone_role_routes import preflight_recovery_call
    from scripts.check_capstone_catalog import fingerprint

    tools = chain("selected")
    route = list(tools)
    tools.update(chain("other"))
    execution = tools[route[4]]["progressive"]["capability"]
    execution["semantics"]["companion_tools"] = ["selected-3"]
    hint = dict(name="selected-3", operation_role="query-preflight/1")
    guards = dict(
        expected_data_environment="synthetic",
        expected_source_sha256=fingerprint("db"),
        expected_service_sha256=fingerprint("first"),
    )
    origin = dict(
        source_instance="db", service_instance="first", data_environment="synthetic"
    )
    scope = dict(
        executed=False,
        source_accessed=False,
        path="/expected_query_ref",
        next_action="prepare_again",
    )
    reason = "query_ref_required"
    if change == "stale":
        reason = "invalid_request"
        scope["source_accessed"] = True
    elif change == "wrong_source":
        origin["source_instance"] = "different"
    elif change == "other_provider":
        hint["name"] = "other-3"
    elif change == "unlinked":
        execution["semantics"]["companion_tools"] = []
    elif change == "truncated":
        execution["truncated_fields"] = ["companion_tools"]
    elif change == "accessed":
        scope["source_accessed"] = True
    elif change == "executed":
        scope["executed"] = True
    elif change == "unpublished":
        del tools[route[3]]
    elif change == "extra_guard":
        guards["expected_query_ref"] = "old"
    reply = dict(
        _meta={"data-gateway/recovery-tool": hint},
        structuredContent=dict(
            status="error",
            data={},
            provenance=origin,
            error=dict(reason=reason, scope=scope),
        ),
    )
    request = {"table": "main.detail"}
    result = preflight_recovery_call(
        {"tools": tools}, route, reply, request=request, guards=guards
    )
    if change in ("missing", "stale"):
        assert result == (route[3], dict(request=request, **guards))
    else:
        assert result is None


@pytest.mark.parametrize(
    "change",
    [
        "query",
        "refresh",
        "other_table",
        "extra",
        "wrong_path",
        "replaced",
        "unsafe",
        "unsupported",
    ],
)
def test_catalog_recovery_checks_original_table_and_live_contract(change):
    from scripts.capstone_role_routes import catalog_recovery_call
    from scripts.check_capstone_catalog import fingerprint

    tools = chain("source")
    route = list(tools)
    guards = dict(
        expected_data_environment="synthetic",
        expected_source_sha256=fingerprint("db"),
        expected_service_sha256=fingerprint("service"),
        expected_source_revision="pin",
    )
    table = "X"
    params = {"refresh": True} if change == "refresh" else {"query": table}
    scope = dict(
        path="/table", value=table, executed=False, next_action=dict(arguments=params)
    )
    reply = dict(
        _meta={
            "data-gateway/recovery-tool": dict(
                name="source-1", operation_role="table-search/1"
            )
        },
        structuredContent=dict(
            status="error",
            data={},
            error=dict(reason="invalid_request", scope=scope),
            provenance=dict(
                source_instance="db",
                service_instance="service",
                data_environment="synthetic",
            ),
        ),
    )
    contracts = {
        k: dict(
            annotations=tools[k]["annotations"],
            inputSchema=dict(type="object", properties={}),
        )
        for k in route[:2]
    }
    search = contracts[route[1]]
    props = search["inputSchema"]["properties"]
    props.update({k: {} for k in [*guards, "query", "refresh"]})
    if change == "other_table":
        params["query"] = "other"
    elif change == "extra":
        params["offset"] = 5
    elif change == "wrong_path":
        scope["path"] = "/request/table"
    elif change == "replaced":
        scope["value"] = "other"
    elif change == "unsafe":
        search["annotations"]["readOnlyHint"] = False
    elif change == "unsupported":
        del props["query"]
    client = SimpleNamespace(exact_contracts=AsyncMock(return_value=contracts))
    result = asyncio.run(
        catalog_recovery_call(
            client, dict(tools=tools), route, reply, table=table, guards=guards
        )
    )
    if change in ("query", "refresh"):
        assert result == (route[1], dict(**params, **guards))
    else:
        assert result is None


@pytest.mark.parametrize("step", [1, 2, 3, 4])
@pytest.mark.parametrize("strict", [False, True])
def test_guard_policy_applies_to_each_selected_business_contract(step, strict):
    from scripts.capstone_role_routes import (
        READ_GUARDS,
        QUERY_FIELDS,
        validate_contracts,
    )

    tools = chain("source")
    route = list(tools)
    contracts = {}
    for index, key in enumerate(route):
        names = set() if not index else READ_GUARDS | QUERY_FIELDS[index - 1]
        contracts[key] = dict(
            inputSchema=dict(
                type="object",
                properties=dict.fromkeys(names, {}),
                required=sorted(READ_GUARDS) if strict and index else [],
            ),
            annotations=tools[key]["annotations"],
        )
    assert validate_contracts(contracts, route, QUERY_FIELDS, guard_policy=strict) == (
        "ok",
        route,
    )
    contracts[route[step]]["inputSchema"]["required"] = ["expected_source_sha256"]
    assert validate_contracts(contracts, route, QUERY_FIELDS, guard_policy=strict) == (
        "read_constraint_contract_mismatch",
        None,
    )


@pytest.mark.parametrize("strict", [False, True])
def test_execution_policy_checked_only_on_execution_path(strict):
    from scripts.capstone_role_routes import (
        READ_GUARDS,
        QUERY_FIELDS,
        validate_contracts,
    )

    tools = chain("source")
    route = list(tools)
    contracts = {}
    for index, key in enumerate(route):
        names = set() if not index else READ_GUARDS | QUERY_FIELDS[index - 1]
        contracts[key] = dict(
            inputSchema=dict(type="object", properties=dict.fromkeys(names, {})),
            annotations=tools[key]["annotations"],
        )
    execute = contracts[route[-1]]["inputSchema"]
    execute["required"] = ["expected_query_ref"] if strict else []
    assert validate_contracts(
        contracts, route, QUERY_FIELDS, query_ref_policy=strict
    ) == ("ok", route)
    assert validate_contracts(
        contracts, route, QUERY_FIELDS, query_ref_policy=not strict
    ) == ("preflight_contract_mismatch", None)
    assert validate_contracts(
        contracts, route[:-1], QUERY_FIELDS[:-1], query_ref_policy=not strict
    ) == ("ok", route[:-1])


def test_native_count_rejects_substituted_preflight_before_execution(monkeypatch):
    pytest.importorskip("capstone_agent.data_gateway_mcp")
    pytest.importorskip("epri_query.server")
    from scripts.check_capstone_native_grants import run, PREPARE, EXECUTE
    from scripts.check_capstone_navigation import count_keys

    async def verify(client, path):
        dispatch = client.call
        calls = []

        async def substitute(key, args, catalog):
            name = catalog["tools"][key]["name"]
            calls.append(name)
            response = await dispatch(key, args, catalog)
            if name == PREPARE:
                plan = response["structuredContent"]["data"]
                assert plan["query_ref"] and plan["execution_allowed"]
                plan["request_sha256"] = "0" * 64
            return response

        monkeypatch.setattr(client, "call", substitute)
        assert await count_keys(client, "synthetic") == (
            "preflight_evidence_mismatch",
            None,
        )
        assert calls[-1] == PREPARE and EXECUTE not in calls
        return {}

    asyncio.run(run(evidence_check=verify, require_read_constraints=True))
