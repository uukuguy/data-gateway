"""Database-specific operation bindings, hosted by the shared registry."""
from data_gateway.providers import ProviderDescriptor


def register_database_provider(registry, backend, config, gateway):
    """Reuse the existing query and error adapter; do not probe the database."""
    from grid_database.database.source_access import DatabaseSourceAccess
    synthetic = config.origin == 'synthetic'
    descriptor = ProviderDescriptor('database.primary',
        '合成数据源' if synthetic else {'sqlite':'SQLite 数据库后端','dameng':'达梦 数据库后端'}[config.driver],
        'synthetic' if synthetic else config.driver, 'database',
        source_id=config.source_id, driver=config.driver, origin=config.origin)
    access = DatabaseSourceAccess(backend)

    def query_records(**arguments):
        return access.response('database_records', backend.query_records, **arguments)

    from data_gateway.provider_contracts import OperationDefinition
    operations = {'records.query': OperationDefinition(query_records, '1')}
    if gateway.catalog.settings.database_series:
        def query_timeseries(mapping, **arguments):
            from grid_database.database.access import query_series
            return query_series(gateway, mapping_id=mapping, **arguments)
        operations['series.query'] = OperationDefinition(query_timeseries, '1')
    registry.register(descriptor, operations)
    return descriptor.provider_id
