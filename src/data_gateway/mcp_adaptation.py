"""Explicit reviewed MCP output adaptation; native contract drift still stops calls."""
from copy import deepcopy
import json
import re

from mcp.server.fastmcp.exceptions import ToolError


def native_contract(tool):
    return {key: deepcopy(tool.get(key, {} if key == 'annotations' else None))
            for key in ('inputSchema', 'outputSchema', 'annotations')}


def validate_adapter(adapter, item):
    from .toolset_runtime import validate_effects, validate_schema
    if not isinstance(adapter, dict) or adapter.get('output_mode') != 'text_json_object' or not isinstance(adapter.get('review_note'), str) or not adapter['review_note'].strip():
        raise ValueError('Reviewed MCP adapter needs text_json_object mode and a review note')
    baseline = adapter.get('native_contract')
    if not isinstance(baseline, dict) or set(baseline) != {'inputSchema', 'outputSchema', 'annotations'}:
        raise ValueError('Reviewed MCP adapter needs the exact native contract')
    if baseline['inputSchema'] != item['input_schema']:
        raise ValueError('Reviewed MCP adapter cannot change input schema')
    validate_schema(baseline['inputSchema'])
    if baseline['outputSchema'] is not None:
        validate_schema(baseline['outputSchema'])
        if baseline['outputSchema'] != item['output_schema']:
            raise ValueError('Reviewed MCP adapter cannot replace an upstream output schema')
    annotations = baseline['annotations']
    if not isinstance(annotations, dict):
        raise ValueError('Invalid native MCP annotations')
    if any(item['annotations'].get(key) != value for key, value in annotations.items()):
        raise ValueError('Reviewed MCP adapter cannot replace upstream annotations')
    validate_effects(item['annotations'])


def review_tool(tool, override=None):
    if override is None:
        return deepcopy(tool)
    if native_contract(tool) != override.get('native_contract'):
        raise ValueError('上游契约已变化，网关补充契约需重新核对')
    result = deepcopy(tool)
    result['outputSchema'] = tool.get('outputSchema') or override.get('output_schema')
    result['annotations'] = {**override.get('annotations', {}), **tool.get('annotations', {})}
    adapter = {k: deepcopy(override.get(k)) for k in ('native_contract', 'output_mode', 'review_note')}
    validate_adapter(adapter, {'input_schema': result['inputSchema'], 'output_schema': result['outputSchema'], 'annotations': result['annotations']})
    result['_adapter'] = adapter
    return result


def matches_native(tool, item):
    adapter = item.get('metadata', {}).get('mcp_adapter')
    if adapter:
        validate_adapter(adapter, item)
        expected = adapter['native_contract']
    else:
        expected = {'inputSchema': item['input_schema'], 'outputSchema': item['output_schema'], 'annotations': item['annotations']}
    return native_contract(tool) == expected


def adapt_result(response, item):
    if not item.get('metadata', {}).get('mcp_adapter') or response.isError or response.structuredContent is not None:
        return response
    if len(response.content) != 1 or response.content[0].type != 'text':
        raise ToolError('Reviewed MCP adapter requires exactly one JSON text block')
    text = response.content[0].text
    if len(text.encode('utf-8')) > 4 * 1024 * 1024:
        raise ToolError('Reviewed MCP response exceeds the 4MB limit')
    try:
        value = json.loads(text)
    except (ValueError, TypeError):
        raise ToolError('Reviewed MCP response is not valid JSON') from None
    if not isinstance(value, dict):
        raise ToolError('Reviewed MCP response must be a JSON object')
    return response.model_copy(update={'structuredContent': value})


RECOVERY_HINT = "data-gateway/recovery-tool"


def _role(tool):
    summary = (tool.contract or {}).get("capability_summary")
    return summary.get("operation_role") if isinstance(summary, dict) else None


def _catalog_inputs(source_role, arguments, scope, params):
    """Bind a directory lookup to the exact rejected table, including join paths."""
    path = scope.get("path")
    if source_role == "table-description/1":
        table = arguments.get("table") if path == "/table" else None
    else:
        request = arguments.get("request")
        if not isinstance(request, dict):
            return None
        table = request.get("table") if path == "/request/table" else None
        joins = request.get("joins", [])
        if not isinstance(joins, list) or len(joins) > 2:
            return None
        for i, join in enumerate(joins):
            if path == f"/request/joins/{i}/table" and isinstance(join, dict):
                table = join.get("table")
    if not isinstance(table, str) or not table or scope.get("value") != table:
        return None
    if params == {"query": table}:
        return {"query": table}
    if params.keys() == {"refresh"} and params["refresh"] is True:
        return {"refresh": True}
    return None


def _query_recovery(runtime, source, arguments, packet):
    """Resolve an authorized read hint without dispatching a recovery call."""
    from .provider_access import current_grant, grant_valid

    source_role = _role(source)
    if source_role not in ("table-description/1", "query-preflight/1", "query-execution/1"):
        return None
    if (
        not isinstance(packet, dict)
        or packet.get("status") != "error"
        or packet.get("data") != {}
    ):
        return None
    error = packet.get("error")
    if not isinstance(error, dict) or error.get("reason") not in (
        "invalid_request",
        "query_ref_required",
        "field_context_changed",
    ):
        return None
    scope = error.get("scope")
    if not isinstance(scope, dict) or scope.get("executed") is not False:
        return None
    action = scope.get("next_action")
    request = arguments.get("request")
    if error["reason"] == "field_context_changed":
        # The context digest covers only the base table. Never redirect a stale
        # context to a join, catalog expansion or a new execution.
        if (
            source_role == "table-description/1"
            or not isinstance(request, dict)
            or scope.get("path") != "/request/expected_field_context_sha256"
            or not isinstance(request.get("expected_field_context_sha256"), str)
            or not re.fullmatch("[0-9a-f]{64}", request["expected_field_context_sha256"])
            or not isinstance(action, dict)
            or action.get("arguments") != {"table": request.get("table")}
        ):
            return None
    if action == "prepare_again":
        if (
            source_role != "query-execution/1"
            or not isinstance(request, dict)
            or scope.get("path") != "/expected_query_ref"
        ):
            return None
        if (
            error["reason"] == "query_ref_required"
            and scope.get("source_accessed") is not False
        ):
            return None
        from .capability_summary import published_summary

        summary = published_summary(source, runtime) or {}
        names = summary.get("companion_tools")
        if not isinstance(names, list):
            return None
        candidates = [
            runtime.tools[name]
            for name in names
            if _role(runtime.tools[name]) == "query-preflight/1"
        ]
        role = "query-preflight/1"
        inputs = {"request": request}
    else:
        if error["reason"] not in ("invalid_request", "field_context_changed") or not isinstance(action, dict):
            return None
        params = action.get("arguments")
        if not isinstance(params, dict):
            return None
        if set(params) == {"table"}:
            if source_role == "table-description/1" or not isinstance(request, dict):
                return None
            table = params["table"]
            joins = request.get("joins", [])
            if not isinstance(table, str) or not table or not isinstance(joins, list):
                return None
            if table != request.get("table") and not any(
                isinstance(join, dict) and join.get("table") == table for join in joins
            ):
                return None
            role = "table-description/1"
            inputs = {"table": table}
        else:
            role = "table-search/1"
            inputs = _catalog_inputs(source_role, arguments, scope, params)
            if inputs is None:
                return None
        native = action.get("tool")
        if (
            not isinstance(native, str)
            or not native
            or "/" in native
            or len(native) > 128
        ):
            return None
        binding = source.definition.execution
        target_name = binding.target.partition("/")[0] + "/" + native
        candidates = [
            runtime.tools[name]
            for name in runtime.published
            if runtime.tools[name].definition.execution.target == target_name
        ]

    valid = grant_valid.get()
    provider = (source.provider_metadata or {}).get("provider_id")
    if not provider or (valid is not None and not valid()):
        return None
    grant = current_grant.get()
    binding = source.definition.execution
    if binding.kind != "mcp":
        return None
    matches = []
    for candidate in candidates:
        execution = candidate.definition.execution
        if (
            execution.kind == "mcp"
            and execution.target.partition("/")[0] == binding.target.partition("/")[0]
            and execution.environment_id == binding.environment_id
            and (candidate.provider_metadata or {}).get("provider_id") == provider
            and (grant is None or grant.allows(candidate))
        ):
            matches.append(candidate)
    if len(matches) != 1:
        return None
    target = matches[0]
    admission = (
        getattr(runtime, "read_admission", {})
        .get("tools", {})
        .get(target.definition.name)
    )
    if admission and admission["status"] == "held":
        return None
    effects = target.annotations
    if (
        _role(target) != role
        or effects is None
        or effects.readOnlyHint is not True
        or effects.destructiveHint is not False
        or effects.openWorldHint is not False
    ):
        return None
    # Never copy arbitrary upstream arguments or expose caller constraints in metadata.
    guards = {
        k: arguments[k]
        for k in (
            "expected_source_revision",
            "expected_data_environment",
            "expected_source_sha256",
            "expected_service_sha256",
        )
        if k in arguments
    }
    inputs.update(guards)
    if not inputs.keys() <= target.definition.input_schema.get("properties", {}).keys():
        return None
    if not target.input_validator().is_valid(inputs):
        return None
    return {"name": target.definition.name, "operation_role": role}


def published_recovery(response, runtime, source, arguments):
    """Preserve native content. Only the gateway can supply this metadata key."""
    from mcp.types import CallToolResult

    if not isinstance(response, CallToolResult):
        return response
    meta = dict(response.meta or {})
    meta.pop(RECOVERY_HINT, None)
    if runtime is not None and not response.isError:
        try:
            hint = _query_recovery(
                runtime, source, arguments, response.structuredContent
            )
        except Exception:
            # Optional guidance must never hide the original upstream outcome.
            hint = None
        if hint:
            meta[RECOVERY_HINT] = hint
    if meta == (response.meta or {}):
        return response
    return response.model_copy(update={"meta": meta or None})
