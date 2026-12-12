"""Explicit reviewed MCP output adaptation; native contract drift still stops calls."""
from copy import deepcopy
import json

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


def _table_recovery(runtime, source, arguments, packet):
    """Resolve a failed query's native table hint within this connection only."""
    from .provider_access import current_grant, grant_valid

    if _role(source) not in ("query-preflight/1", "query-execution/1"):
        return None
    if (
        not isinstance(packet, dict)
        or packet.get("status") != "error"
        or packet.get("data") != {}
    ):
        return None
    error = packet.get("error")
    if not isinstance(error, dict) or error.get("reason") != "invalid_request":
        return None
    scope = error.get("scope")
    if not isinstance(scope, dict) or scope.get("executed") is not False:
        return None
    action = scope.get("next_action")
    if not isinstance(action, dict) or not isinstance(action.get("tool"), str):
        return None
    params = action.get("arguments")
    request = arguments.get("request")
    if (
        not isinstance(request, dict)
        or not isinstance(params, dict)
        or set(params) != {"table"}
    ):
        return None
    table = params["table"]
    joins = request.get("joins", [])
    if not isinstance(table, str) or not table or not isinstance(joins, list):
        return None
    if table != request.get("table") and not any(
        isinstance(join, dict) and join.get("table") == table for join in joins
    ):
        return None

    valid = grant_valid.get()
    provider = (source.provider_metadata or {}).get("provider_id")
    if not provider or (valid is not None and not valid()):
        return None
    grant = current_grant.get()
    binding = source.definition.execution
    connection = binding.target.partition("/")[0]
    native = action["tool"]
    if not native or "/" in native or len(native) > 128:
        return None
    target_name = connection + "/" + native
    matches = []
    for name in runtime.published:
        candidate = runtime.tools[name]
        execution = candidate.definition.execution
        if (
            execution.kind == "mcp"
            and execution.target == target_name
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
        _role(target) != "table-description/1"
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
    inputs = {"table": table, **guards}
    if not inputs.keys() <= target.definition.input_schema.get("properties", {}).keys():
        return None
    if not target.input_validator().is_valid(inputs):
        return None
    return {"name": target.definition.name, "operation_role": "table-description/1"}


def published_recovery(response, runtime, source, arguments):
    """Preserve native content. Only the gateway can supply this metadata key."""
    from mcp.types import CallToolResult

    if not isinstance(response, CallToolResult):
        return response
    meta = dict(response.meta or {})
    meta.pop(RECOVERY_HINT, None)
    if runtime is not None and not response.isError:
        try:
            hint = _table_recovery(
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
