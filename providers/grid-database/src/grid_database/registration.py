"""Database-specific operation bindings, hosted by the shared registry."""
from data_gateway.providers import ProviderDescriptor, opened_provider


def register_database_provider(registry, backend, config, gateway):
    """Reuse the existing query and error adapter; do not probe the database."""
    from grid_database.database.source_access import DatabaseSourceAccess
    synthetic = config.origin == 'synthetic'
    descriptor = ProviderDescriptor('database.primary',
        '合成数据源' if synthetic else {'sqlite':'SQLite 数据库后端','dameng':'达梦 数据库后端'}[config.driver],
        'synthetic' if synthetic else config.driver, 'database',
        source_id=config.source_id, driver=config.driver, origin=config.origin)

    def opened():
        # One call keeps the backend it opened. Do not retarget an access already in flight.
        from data_gateway.instance_data_sources import pinned_backend
        pinned, active = pinned_backend(gateway, 'database')
        if active:
            return pinned
        sources = getattr(gateway, 'data_sources', None)
        if sources is None:
            return backend
        current = sources.open_primary()
        return backend if current is None else current

    def query_records(**arguments):
        from data_gateway.contracts import gap, result
        from data_gateway.source_errors import SourceError
        try:
            active = opened()
        except SourceError as error:
            unavailable = error.reason in {'source_not_connected', 'method_not_supported', 'statistic_not_supported', 'binding_unavailable'}
            return result('unavailable' if unavailable else 'error', gaps=[gap(error.reason, str(error))])
        response = DatabaseSourceAccess(active).response('database_records', active.query_records, **arguments)
        response['provenance']['_call_provider'] = opened_provider(descriptor, active)
        return response

    from data_gateway.provider_contracts import OperationDefinition
    operations = {'records.query': OperationDefinition(query_records, '1')}
    if gateway.catalog.settings.database_series:
        def query_timeseries(mapping, **arguments):
            from data_gateway.contracts import gap, result
            from data_gateway.source_errors import SourceError
            from grid_database.database.access import query_series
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
