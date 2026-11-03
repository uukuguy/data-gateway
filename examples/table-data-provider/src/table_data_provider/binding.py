"""Reviewed mapping from query_source_records onto this provider's native_records.

The fingerprint is the reviewed schema, not a value computed and accepted at startup.
Text search and explicit sort are refused here because the native slice does not provide them.
"""
from data_gateway.contracts import result
from data_gateway.mcp_provider import MCPReadBinding

REVIEWED_FINGERPRINT = 'c1e9efbb9e63d1b2bb02723511b9f41f8cf8b37e9f9fae119e28fc3e151bcd14'


def to_native(arguments):
    if arguments.get('query') or arguments.get('order_by'):
        raise ValueError('native_records does not accept text search or an explicit sort')
    native = {'code': arguments['table']}
    if 'limit' in arguments:
        native['limit'] = arguments['limit']
    if arguments.get('offset'):
        native['offset'] = arguments['offset']
    if arguments.get('columns') is not None:
        native['columns'] = arguments['columns']
    if arguments.get('filters'):
        native['match'] = arguments['filters']
    return native


def to_gateway(native):
    payload = native.structuredContent
    if not isinstance(payload, dict) or not isinstance(payload.get('rows'), list):
        raise ValueError('native records result has no rows')
    return result('ok', {'table': payload.get('code'), 'columns': payload.get('columns') or [],
                         'rows': payload['rows'], 'next_offset': payload.get('next_offset')})


def bindings():
    return [MCPReadBinding('records.query', 'native_records', REVIEWED_FINGERPRINT, to_native, to_gateway)]
