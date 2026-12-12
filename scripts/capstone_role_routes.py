"""Plan a task from published role sequences and verify exact input contracts."""

from scripts.check_capstone_sources import description_keys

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


async def query_route(client, catalog, provider_id=None):
    route = path_from_catalog(catalog, provider_id)
    if not route:
        return "no_unique_authorized_path", None
    guarded = (
        QUERY_FIELDS[0],
        *(fields | {"expected_source_revision"} for fields in QUERY_FIELDS[1:]),
    )
    return await validate_route(client, catalog, route, guarded)


QUERY_FIELDS = ({"limit"}, {"table"}, {"request"}, {"request", "expected_query_ref"})


async def validate_route(client, catalog, route, arguments):
    contracts = await client.exact_contracts(route, catalog)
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
            supplied.update(
                {
                    "expected_data_environment",
                    "expected_source_sha256",
                    "expected_service_sha256",
                }
            )
        if (
            schema.get("type") != "object"
            or (fields is None and schema.get("properties"))
            or not supplied.issubset(schema.get("properties", {}))
            or not set(schema.get("required", [])).issubset(supplied)
        ):
            return "unsupported_contract", None
    return "ok", route
