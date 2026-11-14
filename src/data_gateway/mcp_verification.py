"""Manual native MCP verification, independent of formal publication contracts."""
from datetime import timedelta
import time

from .mcp_refresh import _fingerprint


async def inspect_tools(connection, known_names):
    from .toolset_import import discover
    tools = await discover(connection)
    return [{**tool, 'verification_fingerprint': _fingerprint(tool)} for name, tool in tools.items() if name in known_names]


async def verify_tool(connection, *, name, arguments, fingerprint):
    from .toolset_import import discover, _headers
    from .mcp_provider_connection import connect_mcp_provider
    from .toolset_runtime import validator, validate_schema
    from jsonschema.exceptions import ValidationError
    native = (await discover(connection)).get(name)
    if native is None or _fingerprint(native) != fingerprint:
        raise ValueError('上游工具已变化，请重新进入工具集读取参数')
    if not isinstance(arguments, dict):
        raise ValueError('工具参数必须为JSON对象')
    validate_schema(native['inputSchema'])
    try:
        validator(native['inputSchema']).validate(arguments)
    except ValidationError as exc:
        raise ValueError('输入参数不符合工具定义：' + exc.message) from None
    started = time.monotonic()
    timeout = connection.get('timeout_seconds', 30)
    async with connect_mcp_provider(connection['url'], headers=_headers(connection), timeout=timeout) as owner:
        result = await owner.session.call_tool(name, arguments, read_timeout_seconds=timedelta(seconds=timeout))
    output_validation = 'not_provided'
    if result.isError:
        output_validation = 'upstream_error'
    elif native.get('outputSchema'):
        output_validation = 'missing_structured_content'
        if result.structuredContent is not None:
            try:
                validate_schema(native['outputSchema'])
                validator(native['outputSchema']).validate(result.structuredContent)
                output_validation = 'passed'
            except (ValidationError, ValueError):
                output_validation = 'failed'
    return {'status': 'verified', 'response': result.model_dump(mode='json', exclude_none=True),
            'output_validation': output_validation, 'state': {'elapsed_seconds': round(time.monotonic() - started, 3)},
            'verification_only': True}
