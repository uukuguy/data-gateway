"""Plan a task from published role sequences and verify exact input contracts."""

from scripts.check_capstone_sources import description_keys, reviewed_description

READ_GUARDS = frozenset(
    {"expected_data_environment", "expected_source_sha256", "expected_service_sha256"}
)


def reviewed_contract_policies(catalog, route, baseline):
    if baseline is None:
        return {}
    provider = catalog["tools"][route[0]]["progressive"]["provider_id"]
    row = reviewed_description(baseline, provider)
    return dict(
        guard_policy=row.get("require_read_constraints"),
        query_ref_policy=row.get("require_query_ref"),
    )


QUERY_ROLES = (
    "table-search/1",
    "table-description/1",
    "query-preflight/1",
    "query-execution/1",
)


def path_from_catalog(catalog, provider_id=None, roles=QUERY_ROLES, *, eligible=None):
    """Require a unique path of declared roles inside the selected provider."""
    tools = catalog["tools"]
    by_name = {item["name"]: key for key, item in tools.items()}
    if len(by_name) != len(tools):
        return None
    paths = []
    for provider, start in description_keys(catalog).items():
        if provider_id is not None and provider != provider_id:
            continue
        if eligible is not None and provider not in eligible:
            continue
        stack = [[start]]
        while stack:
            path = stack.pop()
            if len(path) == len(roles) + 1:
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
                    candidate = tools[target]["progressive"]["capability"]
                    if "operation_role" in candidate.get("truncated_fields", []):
                        return None
                    if (
                        candidate["semantics"].get("operation_role")
                        == roles[len(path) - 1]
                    ):
                        stack.append([*path, target])
    return paths[0] if paths else None


async def query_route(client, catalog, provider_id=None, *, baseline=None):
    route = path_from_catalog(catalog, provider_id)
    if not route:
        return "no_unique_authorized_path", None
    guarded = (
        QUERY_FIELDS[0],
        *(fields | {"expected_source_revision"} for fields in QUERY_FIELDS[1:]),
    )
    return await validate_route(client, catalog, route, guarded, baseline=baseline)


QUERY_FIELDS = ({"limit"}, {"table"}, {"request"}, {"request", "expected_query_ref"})


async def validate_route(client, catalog, route, arguments, *, baseline=None):
    contracts = await client.exact_contracts(route, catalog)
    return validate_contracts(
        contracts,
        route,
        arguments,
        **reviewed_contract_policies(catalog, route, baseline),
    )


def validate_contracts(
    contracts, route, arguments, *, guard_policy=None, query_ref_policy=None
):
    for key, fields in zip(route, (None, *arguments), strict=True):
        tool = contracts[key]
        effects = tool["annotations"]
        if (
            effects.get("readOnlyHint") is not True
            or effects.get("destructiveHint") is not False
            or effects.get("openWorldHint") is not False
        ):
            return "unsafe_tool", None
        schema = tool["inputSchema"]
        supplied = set(fields or ())
        if fields is not None:
            supplied.update(READ_GUARDS)
            if query_ref_policy is not None and "expected_query_ref" in supplied:
                required_ref = "expected_query_ref" in schema.get("required", [])
                if required_ref != query_ref_policy:
                    return "preflight_contract_mismatch", None
            if guard_policy is not None:
                required = READ_GUARDS.intersection(schema.get("required", []))
                expected = READ_GUARDS if guard_policy else frozenset()
                if required != expected:
                    return "read_constraint_contract_mismatch", None
        if (
            schema.get("type") != "object"
            or (fields is None and schema.get("properties"))
            or not supplied.issubset(schema.get("properties", {}))
            or not set(schema.get("required", [])).issubset(supplied)
        ):
            return "unsupported_contract", None
    return "ok", route


def _recovery_error(catalog, route, reply, guards, index):
    from scripts.check_capstone_catalog import fingerprint

    if not isinstance(guards, dict):
        return None
    if not route or len(route) != len(QUERY_ROLES) + 1 or reply.get("isError"):
        return None
    entry = catalog["tools"].get(route[index])
    if not entry:
        return None
    provider = entry["progressive"]["provider_id"]
    if not provider or path_from_catalog(catalog, provider) != route:
        return None
    meta = reply.get("_meta")
    if not isinstance(meta, dict) or meta.get("data-gateway/recovery-tool") != {
        "name": entry["name"],
        "operation_role": QUERY_ROLES[index - 1],
    }:
        return None
    packet = reply.get("structuredContent")
    if (
        not isinstance(packet, dict)
        or packet.get("status") != "error"
        or packet.get("data") != {}
    ):
        return None
    error = packet.get("error")
    if not isinstance(error, dict):
        return None
    scope = error.get("scope")
    if not isinstance(scope, dict) or scope.get("executed") is not False:
        return None
    origin = packet.get("provenance")
    if not isinstance(origin, dict) or not all(
        isinstance(origin.get(k), str) and origin[k].strip()
        for k in ("source_instance", "service_instance", "data_environment")
    ):
        return None
    expected = {
        "expected_data_environment": origin["data_environment"],
        "expected_source_sha256": fingerprint(origin["source_instance"]),
        "expected_service_sha256": fingerprint(origin["service_instance"]),
    }
    if "expected_source_revision" in guards:
        revision = guards["expected_source_revision"]
        if not isinstance(revision, str) or not revision:
            return None
        expected["expected_source_revision"] = revision
    if guards != expected or origin["data_environment"] == "unknown":
        return None
    return error


def table_recovery_call(catalog, route, reply, *, table, guards):
    """Plan one schema read on a verified query_route. Never replay the failed query."""
    if not isinstance(table, str) or not table:
        return None
    error = _recovery_error(catalog, route, reply, guards, 2)
    if not error or error.get("reason") != "invalid_request":
        return None
    action = error["scope"].get("next_action")
    if not isinstance(action, dict) or action.get("arguments") != {"table": table}:
        return None
    return route[2], dict(table=table, **guards)


def field_recovery_call(
    catalog, route, reply, *, request, guards, numeric_terms=None, calendar_terms=None
):
    """Use only the caller's original column clues and constraints for rediscovery."""
    import re
    from scripts.capstone_field_terms import arguments, field_options

    error = _recovery_error(catalog, route, reply, guards, 2)
    if (
        not error
        or error.get("reason") != "field_context_changed"
        or not isinstance(request, dict)
    ):
        return None
    scope = error["scope"]
    action = scope.get("next_action")
    table = request.get("table")
    context = request.get("expected_field_context_sha256")
    if (
        not isinstance(table, str)
        or not table.strip()
        or not isinstance(context, str)
        or not re.fullmatch("[0-9a-f]{64}", context)
        or scope.get("path") != "/request/expected_field_context_sha256"
        or not isinstance(action, dict)
        or action.get("arguments") != {"table": table}
    ):
        return None
    try:
        options = field_options(numeric_terms, calendar_terms)
    except ValueError:
        return None
    if not options:
        return None
    return route[2], dict(table=table, **guards, **arguments(options))


def preflight_recovery_call(catalog, route, reply, *, request, guards):
    """Build a preflight only, using the caller's own request and verified guards."""
    if not isinstance(request, dict) or not request:
        return None
    error = _recovery_error(catalog, route, reply, guards, 3)
    if not error or error.get("reason") not in (
        "query_ref_required",
        "invalid_request",
    ):
        return None
    scope = error["scope"]
    if (
        scope.get("path") != "/expected_query_ref"
        or scope.get("next_action") != "prepare_again"
    ):
        return None
    if (
        error["reason"] == "query_ref_required"
        and scope.get("source_accessed") is not False
    ):
        return None
    execution = catalog["tools"][route[4]]["progressive"]["capability"]
    links = execution["semantics"].get("companion_tools")
    if (
        "companion_tools" in execution.get("truncated_fields", [])
        or not isinstance(links, list)
        or catalog["tools"][route[3]]["name"] not in links
    ):
        return None
    return route[3], dict(request=request, **guards)


async def catalog_recovery_call(client, catalog, route, reply, *, table, guards):
    """Plan a catalog read after a failed description. Never select a replacement table."""
    if not isinstance(table, str) or not table:
        return None
    error = _recovery_error(catalog, route, reply, guards, 1)
    if not error or error.get("reason") != "invalid_request":
        return None
    scope = error["scope"]
    if scope.get("path") != "/table" or scope.get("value") != table:
        return None
    action = scope.get("next_action")
    params = action.get("arguments") if isinstance(action, dict) else None
    if params == {"query": table}:
        inputs = {"query": table}
    elif (
        isinstance(params, dict)
        and params.keys() == {"refresh"}
        and params["refresh"] is True
    ):
        inputs = {"refresh": True}
    else:
        return None
    inputs.update(guards)
    status, _ = await validate_route(client, catalog, route[:2], (set(inputs),))
    if status != "ok":
        return None
    return route[1], inputs
