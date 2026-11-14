"""Stable business catalog; source configuration and observed coverage are separate."""
MODEL_TOOLS = {'locate_network_model_objects', 'open_network_model_view', 'read_network_model_view', 'get_network_topology_view', 'discover_network_models', 'inspect_network_model', 'build_network_model', 'get_network_model_job', 'get_network_model_artifact', 'read_network_model_artifact'}
READONLY_SQL_TOOLS = {'prepare_readonly_sql', 'execute_readonly_sql'}
GROUPS = {'agent_contracts': {'discover_gateway', 'describe_gateway_contract', 'check_gateway_contract'}, 'readonly_sql': READONLY_SQL_TOOLS, 'network_models': MODEL_TOOLS, 'rules': {'discover_data_inventory', 'discover_region_scopes', 'resolve_region_scope', 'discover_data_capabilities'}, 'datasets': {'find_operation_data'}, 'timeseries': {'get_operation_series', 'get_operation_statistics'}, 'records': {'query_operation_records'}, 'snapshot': {'get_network_snapshot'}, 'documents': {'search_operation_documents'}, 'service_bus': {'discover_measurement_services', 'query_measurement_history', 'query_measurement_batch'}, 'source_metadata': {'list_source_tables', 'query_source_metadata'}, 'metadata': {'summarize_region_resources', 'discover_power_resource_types', 'list_power_resources', 'get_power_resource', 'get_section_definition', 'list_object_metrics', 'list_region_objects', 'get_region_members', 'get_network_connectivity', 'discover_object_catalog', 'discover_business_services', 'find_business_objects', 'get_business_object', 'describe_source_table', 'find_related_objects', 'search_data_catalog', 'describe_data_table', 'prepare_data_query', 'execute_data_query', 'profile_data_table', 'check_data_relation'}, 'database_records': {'find_weather_stations', 'summarize_distribution_outages', 'query_grid_weather', 'summarize_grid_weather_days', 'query_distribution_events', 'find_transfer_routes', 'query_transfer_plans', 'get_transfer_route_paths', 'query_source_records'}, 'database_metrics': {'align_grid_weather_with_metric', 'discover_metric_sources', 'query_object_series', 'get_metric_availability', 'query_database_series', 'align_object_metrics', 'get_metric_coverage_report'}, 'coverage_index': {'list_metric_coverage_index'}}
GROUPS['service_bus'].update({'prepare_measurement_query','fetch_measurements','read_measurement_result','align_measurements','summarize_measurements','compare_measurements','detect_measurement_events','find_similar_windows','decompose_measurement_change','assess_measurement_quality','select_measurement_results','extract_measurement_windows','prepare_measurement_analysis','start_measurement_analysis','advance_measurement_analysis','get_measurement_analysis_job','cancel_measurement_analysis'})
GROUPS['service_bus'].update({'calculate_measurement_features','prepare_measurement_features','derive_measurements','aggregate_measurements','compare_measurement_periods','prepare_measurement_aggregation','plan_measurement_exploration', 'read_measurement_exploration_coverage', 'overview_measurements', 'profile_measurement_patterns'})
GROUPS['bus_queries']={'prepare_bus_query','execute_bus_query','prepare_bus_readonly_sql','execute_bus_readonly_sql'}
GROUPS['bus_models'] = {'discover_production_measurement_samples','discover_production_measurement_keys','convert_bus_records_to_measurements','plan_production_measurement_exploration','read_production_measurement_coverage','discover_production_measurements','prepare_production_measurement_query','fetch_production_measurements','refresh_bus_directory','search_bus_directory','find_bus_organizations','get_bus_organization','discover_bus_models','query_bus_model_records','search_bus_catalog','refresh_bus_catalog'}
from ..grid_tool_catalog import GRID_TOOLSETS as TOOLSETS, PLATFORM_TOOLS, selection
ALL_TOOLS = set(PLATFORM_TOOLS).union(*(set(group['tools']) for group in TOOLSETS.values()))
SERVICE_TOOLS = {key: set(group['tools']) for key, group in TOOLSETS.items()}

def _probe_backend(gateway, name):
    # getattr does not catch a raising property. Only this reason is an unavailable saved binding.
    from ..source_errors import SourceError
    try:
        return getattr(gateway, name), False
    except SourceError as error:
        if error.reason != 'binding_unavailable':
            raise
        return None, True

def publication(gateway):
    from .facade import provider_context
    gateway=provider_context(gateway)
    settings = getattr(getattr(gateway, 'catalog', None), 'settings', None)
    return selection(_source_publication(gateway), settings)

def _source_publication(gateway):
    settings = getattr(getattr(gateway, 'catalog', None), 'settings', None)
    if settings is None:
        return {'label': '未提供后端配置', 'published_tools': sorted(ALL_TOOLS), 'unpublished_tools': [], 'configured_tools': sorted(ALL_TOOLS), 'tool_availability': {n: {'status': 'unknown', 'live_data_verified': False} for n in sorted(ALL_TOOLS)}, 'service_bus': {'enabled': False}}
    database_backend, database_down = _probe_backend(gateway, 'database')
    metadata_backend, metadata_down = _probe_backend(gateway, 'metadata_database')
    # The saved binding is still the configured backend. Do not publish those tools as not_configured.
    database = database_backend is not None or database_down
    metadata = metadata_backend is not None or metadata_down
    # The native bus is a separate provider connection, not a database backend switch.
    bus = settings.measurement.mode != 'disabled'
    source_metadata = settings.source_metadata is not None
    mappings = database and bool(settings.database_series)
    dataset_catalog = bool(settings.datasets)
    enabled = {'agent_contracts': True, 'readonly_sql': database_backend is not None and database_backend.driver.name == 'sqlite', 'network_models': database and settings.network_models is not None, 'rules': True, 'datasets': dataset_catalog, 'timeseries': dataset_catalog, 'records': dataset_catalog, 'snapshot': dataset_catalog, 'documents': dataset_catalog, 'service_bus': bus, 'bus_models': bool(settings.service_bus_models), 'bus_queries': bool(settings.service_bus_queries), 'source_metadata': source_metadata, 'metadata': metadata, 'database_records': database, 'database_metrics': mappings, 'coverage_index': mappings and settings.limits.cache_path is not None}
    replacements = {'service_bus': ['list_object_metrics', 'discover_metric_sources', 'query_object_series'] if mappings else [], 'datasets': ['discover_business_services'] if metadata else [], 'timeseries': ['query_object_series'] if mappings else [], 'records': ['query_distribution_events'] if database else [], 'snapshot': ['get_network_connectivity'] if metadata else []}
    unavailable = []
    for group, names in GROUPS.items():
        if enabled[group]:
            continue
        reason = 'service_bus_not_selected_or_disabled' if group == 'service_bus' else 'registered_dataset_catalog_not_configured' if group in {'datasets', 'timeseries', 'records', 'snapshot', 'documents'} else 'required_backend_or_adapter_not_configured'
        unavailable.extend(({'tool': name, 'reason': reason, 'requirement': group, 'alternatives': replacements.get(group, [])} for name in names))
    published = sorted((name for group, names in GROUPS.items() if enabled[group] for name in names))
    registry = getattr(gateway, 'providers', None)
    provider_tools = set()
    if registry is not None:
        for tool, attribute, operation in (('query_source_records', 'record_provider_id', 'records.query'), ('query_database_series', 'series_provider_id', 'series.query')):
            if registry.has_operation(getattr(gateway, attribute, None), operation):
                provider_tools.add(tool)
    # Dataset-backed tools can be explicitly registered even though they are no
    # longer part of the default catalog. Runtime registration/admission still
    # determines whether they are exposed. Do not restore retired bus defaults.
    explicit_datasets = set().union(*(GROUPS[group] for group in ('datasets', 'timeseries', 'records', 'snapshot', 'documents'))) if dataset_catalog else set()
    available_names = ALL_TOOLS | explicit_datasets | provider_tools
    published = sorted((set(published) | provider_tools) & available_names)
    driver_label = {'sqlite': 'SQLite', 'dameng': '达梦'}.get(database_backend.driver.name, database_backend.driver.name) if database_backend is not None else None
    label = f'{driver_label} 数据库后端' if database_backend is not None else '服务总线后端（数据库元数据）' if bus and metadata_backend is not None else '服务总线后端' if bus else '数据库元数据后端' if metadata_backend is not None else '数据库后端' if database_down else '本地配置数据'
    synthetic = getattr(gateway, 'synthetic_context', None) is not None or (settings.database is not None and settings.database.origin == 'synthetic') or (bool(settings.datasets) and all((d.origin == 'synthetic' for d in settings.datasets)))
    if provider_tools and (not database) and (not bus) and (not metadata):
        label = '外部适配数据源'
    if synthetic:
        label = '合成数据源'
    missing = {entry['tool']: entry for entry in unavailable}
    availability = {name: {'status': 'configured', 'live_data_verified': False} if name in published else {'status': 'not_configured', 'live_data_verified': False, **missing[name]} for name in sorted(available_names)}
    return {'label': label, 'published_tools': published, 'unpublished_tools': sorted(set(ALL_TOOLS) - set(published)), 'configured_tools': published, 'tool_availability': availability, 'service_bus': {'enabled': bus, 'configured_mode': settings.measurement.mode}, 'database_measurements': {'enabled': bool(mappings), 'configured_mapping_count': len(settings.database_series)}, 'publication_basis': 'only configured capabilities are published; unwired tools are omitted from the client catalog'}
