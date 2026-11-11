"""Explicit provider bindings, separate from MCP tool names and physical drivers.

This slice binds database record and mapped time-series reads. MCP and service-bus adapters
are not implemented here; registering a descriptor is not proof of coverage.
"""
from dataclasses import asdict, dataclass
from collections.abc import Callable, Mapping

from .contracts import Result, gap, result


@dataclass(frozen=True)
class ProviderDescriptor:
    provider_id: str
    label: str
    kind: str
    channel: str
    source_id: str | None = None
    driver: str | None = None
    origin: str = 'source'

    def __post_init__(self):
        if not all(isinstance(v, str) and v.strip() for v in
                   (self.provider_id, self.label, self.kind, self.channel)):
            raise ValueError('Provider identity and channel must be nonempty strings')


class ProviderRegistry:
    def __init__(self):
        self._providers = {}
        self._contracts = {}

    def register(self, descriptor: ProviderDescriptor, operations: Mapping[str, Callable]):
        if descriptor.provider_id in self._providers:
            raise ValueError('Provider already registered: ' + descriptor.provider_id)
        from .provider_contracts import normalize_operation
        normalized = {}
        contracts = {}
        for name, value in operations.items():
            if not isinstance(name,str) or not name.strip():
                raise ValueError('Operation requires an explicit name')
            normalized[name], contracts[name] = normalize_operation(value)
        self._providers[descriptor.provider_id] = (descriptor, normalized)
        self._contracts[descriptor.provider_id] = contracts

    def register_operation(self, provider_id, operation, definition):
        from .provider_contracts import normalize_operation
        if provider_id not in self._providers:
            raise ValueError('Provider must be registered first')
        operations = self._providers[provider_id][1]
        if not isinstance(operation,str) or not operation.strip() or operation in operations:
            raise ValueError('Operation name must be new; existing bindings cannot be overwritten')
        handler, contract = normalize_operation(definition)
        operations[operation] = handler
        self._contracts[provider_id][operation] = contract

    def bind(self, provider_id, operation, revision):
        from .provider_contracts import OperationBinding
        binding = OperationBinding(provider_id,operation,revision)
        if self._contracts.get(provider_id,{}).get(operation,{}).get('revision') != revision:
            raise ValueError('Requested operation revision is not registered')
        return binding

    def execute_binding(self, binding, **arguments):
        from .provider_contracts import OperationBinding
        if not isinstance(binding,OperationBinding):
            raise ValueError('Expected an explicit OperationBinding')
        from .execution_budget import checkpoint
        checkpoint()
        actual = self._contracts.get(binding.provider_id,{}).get(binding.operation,{}).get('revision')
        if actual != binding.revision:
            return result('unavailable',gaps=[gap('provider_operation_revision_mismatch',
                'Requested operation revision is not registered; no fallback attempted',
                provider_id=binding.provider_id,operation=binding.operation,expected_revision=binding.revision,actual_revision=actual)],
                provenance={'source_access':{'status':'not_attempted'}})
        return self.execute(binding.provider_id,binding.operation,**arguments)

    def has_operation(self, provider_id, operation):
        entry = self._providers.get(provider_id)
        return entry is not None and operation in entry[1]

    def describe(self):
        from copy import deepcopy
        return [{**asdict(descriptor), 'configured_operations': sorted(operations),
                 'operation_contracts': deepcopy(self._contracts[descriptor.provider_id]),
                 'live_data_verified': False, 'coverage_verified': False,
                 'operation_inventory_complete': False,
                 'operation_scope': 'explicit_adapter_bindings_only'}
                for _, (descriptor, operations) in sorted(self._providers.items())]

    async def execute_async(self, provider_id, operation, *, timeout, limiter, **arguments):
        """Async entry shares the same routing, capacity and request budget."""
        from functools import partial
        from .execution_budget import run_with_budget
        return await run_with_budget(partial(self.execute, provider_id, operation, **arguments), timeout, limiter)

    def execute(self, provider_id, operation, **arguments):
        from .execution_budget import checkpoint
        checkpoint()
        entry = self._providers.get(provider_id)
        if entry is None:
            return result('unavailable', gaps=[gap('provider_not_registered',
                'Requested provider is not registered; no fallback attempted', provider_id=provider_id)],
                provenance={'source_access': {'status': 'not_attempted'}})
        descriptor, operations = entry
        if operation not in operations:
            return result('unavailable', gaps=[gap('source_capability_not_configured',
                'Requested operation is not configured; no fallback attempted',
                provider_id=provider_id, operation=operation)],
                provenance={'provider': asdict(descriptor), 'source_access': {'status': 'not_attempted'}})
        from .diagnostics import span
        with span('provider.execute') as trace:
            trace.update(provider_id=descriptor.provider_id, operation=operation, channel=descriptor.channel,
                         operation_revision=self._contracts[provider_id][operation]['revision'])
            handler = operations[operation]
            import inspect
            if inspect.iscoroutinefunction(handler) or inspect.iscoroutinefunction(getattr(handler, '__call__', None)):
                import anyio
                from .execution_budget import remaining_timeout
                async def invoke():
                    # The worker's context (including deadline and trace) flows back to the event loop.
                    with anyio.fail_after(remaining_timeout(float('inf'))):
                        return await handler(**arguments)
                try:
                    raw = anyio.from_thread.run(invoke)
                except TimeoutError as exc:
                    from .measurement import SourceError
                    raise SourceError('query_timeout', 'Provider request time budget exhausted') from exc
            else:
                raw = handler(**arguments)
            response = Result.model_validate(raw).model_dump(mode='json')
            checkpoint()
            trace['result_status'] = response['status']
        # The handler records the backend this call opened. Other providers keep the registered descriptor.
        identity = response['provenance'].pop('_call_provider', None)
        response['provenance']['provider'] = identity if isinstance(identity, dict) else asdict(descriptor)
        return response


def opened_provider(descriptor, backend):
    """Snapshot of the backend this call opened. Does not mutate the frozen descriptor."""
    origin = backend.origin
    driver = backend.driver.name
    synthetic = origin == 'synthetic'
    identity = asdict(descriptor)
    identity['label'] = '合成数据源' if synthetic else {'sqlite': 'SQLite 数据库后端', 'dameng': '达梦 数据库后端'}.get(driver, descriptor.label)
    identity['kind'] = 'synthetic' if synthetic else driver
    identity['source_id'] = backend.source_id
    identity['driver'] = driver
    identity['origin'] = origin
    return identity


def register_database_provider(registry, backend, config, gateway):
    """Reuse the existing query and error adapter; do not probe the database."""
    from .database.source_access import DatabaseSourceAccess
    synthetic = config.origin == 'synthetic'
    descriptor = ProviderDescriptor('database.primary',
        '合成数据源' if synthetic else {'sqlite':'SQLite 数据库后端','dameng':'达梦 数据库后端'}[config.driver],
        'synthetic' if synthetic else config.driver, 'database',
        source_id=config.source_id, driver=config.driver, origin=config.origin)

    def opened():
        # One call keeps the backend it opened. Do not retarget an access already in flight.
        from .instance_data_sources import pinned_backend
        pinned, active = pinned_backend(gateway, 'database')
        if active:
            return pinned
        sources = getattr(gateway, 'data_sources', None)
        if sources is None:
            return backend
        current = sources.open_primary()
        return backend if current is None else current

    def query_records(**arguments):
        from .contracts import gap, result
        from .source_errors import SourceError
        try:
            active = opened()
        except SourceError as error:
            unavailable = error.reason in {'source_not_connected', 'method_not_supported', 'statistic_not_supported', 'binding_unavailable'}
            return result('unavailable' if unavailable else 'error', gaps=[gap(error.reason, str(error))])
        response = DatabaseSourceAccess(active).response('database_records', active.query_records, **arguments)
        response['provenance']['_call_provider'] = opened_provider(descriptor, active)
        return response

    from .provider_contracts import OperationDefinition
    operations = {'records.query': OperationDefinition(query_records, '1')}
    if gateway.catalog.settings.database_series:
        def query_timeseries(mapping, **arguments):
            from .contracts import gap, result
            from .database.access import query_series
            from .source_errors import SourceError
            try:
                active = opened()
            except SourceError as error:
                unavailable = error.reason in {'source_not_connected', 'method_not_supported', 'statistic_not_supported', 'binding_unavailable'}
                return result('unavailable' if unavailable else 'error', gaps=[gap(error.reason, str(error))])
            response = query_series(gateway, mapping_id=mapping, opened_backend=active, **arguments)
            if isinstance(response, dict) and isinstance(response.get('provenance'), dict):
                response['provenance']['_call_provider'] = opened_provider(descriptor, active)
            return response
        operations['series.query'] = OperationDefinition(query_timeseries, '1')
    registry.register(descriptor, operations)
    return descriptor.provider_id
