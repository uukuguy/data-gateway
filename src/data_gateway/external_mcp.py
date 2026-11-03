"""Hold a reviewed external MCP for the life of the gateway process.

The adapter module supplies the bindings and the saved schema fingerprint.
This module does not discover a database or accept a fingerprint from the endpoint.
"""
from contextlib import asynccontextmanager

from .provider_contracts import OperationDefinition
from .providers import ProviderDescriptor
from .toolset_import import _headers
from .toolset_runtime import import_callable


def _source_error(exc):
    """The HTTP client wraps a rejected binding in a task-group error. Keep the source reason."""
    from .measurement import SourceError
    if isinstance(exc, SourceError):
        return exc
    children = list(getattr(exc, 'exceptions', ()))
    for link in (exc.__cause__, exc.__context__):
        if link is not None:
            children.append(link)
    for child in children:
        found = _source_error(child)
        if found is not None:
            return found
    return None


@asynccontextmanager
async def install_external_mcp(gateway):
    items = list(gateway.catalog.settings.external_mcp)
    if not items:
        yield
        return
    from contextlib import AsyncExitStack
    from .default_toolsets.facade import provider_context
    from .mcp_provider_connection import connect_mcp_provider
    facade = provider_context(gateway)
    try:
        async with AsyncExitStack() as stack:
            for item in items:
                bindings = import_callable(item.adapter)()
                if not isinstance(bindings, list) or not any(getattr(binding, 'operation', None) == 'records.query' for binding in bindings):
                    raise ValueError('External MCP adapter must return a records.query binding')
                if facade.record_provider_id is not None:
                    raise ValueError('Record provider is already bound')
                owner = await stack.enter_async_context(connect_mcp_provider(
                    item.endpoint, headers=_headers({'headers_env': dict(item.headers_env)}), timeout=item.timeout_seconds))
                adapter = await owner.bind(bindings, timeout=item.timeout_seconds)
                facade.providers.register(ProviderDescriptor(
                    item.provider_id, item.label, 'external', 'mcp', source_id=item.source_id or item.provider_id, origin=item.origin),
                    {name: OperationDefinition(handler, revision='1') for name, handler in adapter.operations().items()})
                facade.record_provider_id = item.provider_id
            yield
    except BaseException as exc:
        found = _source_error(exc)
        if found is None or found is exc:
            raise
        raise found from None
