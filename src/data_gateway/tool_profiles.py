"""Configuration-level publication rules. Connectivity and row coverage remain query evidence."""
GROUPS = {
 'rules': {'discover_region_scopes','resolve_region_scope','discover_data_capabilities'},
 'datasets': {'find_operation_data'},
 'timeseries': {'get_operation_series','get_operation_statistics'},
 'records': {'query_operation_records'},
 'snapshot': {'get_network_snapshot'},
 'documents': {'search_operation_documents'},
 'service_bus': {'discover_measurement_services','query_measurement_history'},
 'source_metadata': {'list_source_tables','query_source_metadata'},
 'source_series': {'query_source_series','query_source_statistics'},
 'metadata': {'summarize_region_resources','discover_power_resource_types','list_power_resources','get_power_resource',
              'get_section_definition','list_object_metrics','list_region_objects','get_region_members',
              'get_network_connectivity','discover_business_services','find_business_objects','get_business_object',
              'describe_source_table','find_related_objects','search_data_catalog','describe_data_table',
              'prepare_data_query','execute_data_query','profile_data_table','check_data_relation'},
 'database_records': {'find_weather_stations','summarize_distribution_outages','query_grid_weather',
                      'query_distribution_events','find_transfer_routes','query_transfer_plans','get_transfer_route_paths','query_source_records'},
 'database_metrics': {'align_grid_weather_with_metric','discover_metric_sources','query_object_series','get_metric_availability',
                      'query_database_series','align_object_metrics','get_metric_coverage_report'},
 'coverage_index': {'list_metric_coverage_index'},
}
ALL_TOOLS = set().union(*GROUPS.values())

SERVICE_TOOLS = {
 'objects': {'find_business_objects','get_business_object','find_related_objects','get_region_members','list_region_objects'},
 'operation': {'list_object_metrics','discover_metric_sources','query_object_series','get_metric_availability',
               'query_database_series','get_metric_coverage_report','list_metric_coverage_index','align_object_metrics',
               'discover_measurement_services','query_measurement_history','get_operation_series','get_operation_statistics'},
 'network_model': {'get_network_connectivity','get_network_snapshot'},
 'resources': {'discover_power_resource_types','list_power_resources','get_power_resource','summarize_region_resources'},
 'weather': {'find_weather_stations','query_grid_weather','align_grid_weather_with_metric'},
 'events': {'query_distribution_events','summarize_distribution_outages'},
 'forecasts': {'query_transfer_plans'},
 'corridors': {'find_transfer_routes','get_transfer_route_paths','get_section_definition'},
}


def publication(gateway):
    settings=getattr(getattr(gateway,'catalog',None),'settings',None)
    if settings is None:
        return {'label':'未提供后端配置','published_tools':sorted(ALL_TOOLS),'unpublished_tools':[],
                'service_bus':{'enabled':False}}
    database=getattr(gateway,'database',None) is not None
    metadata=getattr(gateway,'metadata_database',None) is not None
    bus=settings.data_backend=='service_bus' and settings.measurement.mode!='disabled'
    source_metadata=metadata or settings.source_metadata is not None
    mappings=database and bool(settings.database_series)
    # The registered-dataset API is one generic contract, including explicit
    # unavailable declarations used for gap diagnosis. Publish it only when a
    # dataset catalog is configured; individual missing kinds remain data gaps.
    dataset_catalog=bool(settings.datasets)
    enabled={'rules':True,'datasets':dataset_catalog,'timeseries':dataset_catalog,
             'records':dataset_catalog,'snapshot':dataset_catalog,'documents':dataset_catalog,
             'service_bus':bus,'source_metadata':source_metadata,'source_series':bus and source_metadata and not metadata,
             'metadata':metadata,'database_records':database,'database_metrics':mappings,
             'coverage_index':mappings and gateway.cache.path is not None}
    replacements={'service_bus':['list_object_metrics','discover_metric_sources','query_object_series'] if mappings else [],
                  'datasets':['discover_business_services'] if metadata else [],
                  'timeseries':['query_object_series'] if mappings else [],
                  'records':['query_distribution_events'] if database else [],
                  'snapshot':['get_network_connectivity'] if metadata else []}
    unavailable=[]
    for group,names in GROUPS.items():
        if enabled[group]:continue
        reason=('service_bus_not_selected_or_disabled' if group=='service_bus' else
                'registered_dataset_catalog_not_configured' if group in {'datasets','timeseries','records','snapshot','documents'} else
                'required_backend_or_adapter_not_configured')
        unavailable.extend({'tool':name,'reason':reason,'requirement':group,'alternatives':replacements.get(group,[])} for name in names)
    published=sorted(name for group,names in GROUPS.items() if enabled[group] for name in names)
    driver_label={'sqlite':'SQLite','dameng':'达梦'}.get(gateway.database.driver.name,gateway.database.driver.name) if database else None
    label=(f'{driver_label} 数据库后端' if database else
           '服务总线后端（数据库元数据）' if bus and metadata else '服务总线后端' if bus else
           '数据库元数据后端' if metadata else '本地配置数据')
    return {'label':label,'published_tools':published,'unpublished_tools':sorted(unavailable,key=lambda x:x['tool']),
            'service_bus':{'enabled':bus,'configured_mode':settings.measurement.mode},
            'database_measurements':{'enabled':bool(mappings),'configured_mapping_count':len(settings.database_series)},
            'publication_basis':'configured backend and adapters; not live connectivity or row completeness'}
