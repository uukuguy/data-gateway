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
