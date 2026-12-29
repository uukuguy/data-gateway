"""Data operations owned by this toolset."""
from data_gateway.contracts import gap, result



class Operations:
    def find_related_objects(self, object_ref, source_type, relation, limit=20, offset=0):
        return self._business_response('reverse', object_ref=object_ref, source_type=source_type,
                                       relation=relation, limit=limit, offset=offset)


    def list_region_objects(self, scope, object_type, limit=20, offset=0, expected_scope_ref=None):
        from data_gateway.instance_data_sources import call_binding_failure, captured_backends
        from grid_database.domain.region_inventory import RegionInventory
        from grid_database.database.source_access import DatabaseSourceAccess
        with captured_backends(self) as held:
            failure=call_binding_failure(held)
            if failure is not None:return failure
            if held.metadata is None:
                return result('unavailable', gaps=[gap('metadata_not_connected','Regional objects are not configured')])
            response=DatabaseSourceAccess(held.metadata).response('region_inventory',RegionInventory(held.metadata).list,
                scope=scope,object_type=object_type,limit=limit,offset=offset,expected_scope_ref=expected_scope_ref)
            if response['status']=='ok' and response['data'].get('gaps'):
                response['status']='partial'
                response['gaps']=[gap(g['reason'],g['message']) for g in response['data']['gaps']]
            return response


    def get_region_members(self, scope, limit=50, offset=0, expected_scope_ref=None):
        from data_gateway.instance_data_sources import call_binding_failure, captured_backends
        with captured_backends(self) as held:
            failure=call_binding_failure(held)
            if failure is not None:return failure
            if held.metadata is None:
                return result('unavailable', gaps=[gap('metadata_not_connected', 'Region hierarchy source is not configured')])
            from grid_database.domain.region_members import RegionMembers
            from grid_database.database.source_access import DatabaseSourceAccess
            service = RegionMembers(held.metadata, timeout=self.limits.max_query_seconds)
            return DatabaseSourceAccess(held.metadata).response('region_members', service.query,
                scope=scope, limit=limit, offset=offset, expected_scope_ref=expected_scope_ref)


    def discover_region_scopes(self):
        from grid_database.domain.regions import discover_region_scopes
        return result('ok', discover_region_scopes(), provenance={'definition_source': 'approved_business_rules', 'source_database_contacted': False})


    def resolve_region_scope(self, scope):
        from grid_database.domain.regions import resolve_region_scope
        return result('ok', resolve_region_scope(scope), provenance={'definition_source': 'approved_business_rules', 'source_database_contacted': False})


    def discover_business_services(self):
        from data_gateway.instance_data_sources import call_binding_failure, captured_backends
        from data_gateway.tool_profiles import publication, SERVICE_TOOLS
        # One pin covers the catalog read, publication, and the model holder.
        with captured_backends(self) as held:
            failure=call_binding_failure(held)
            if failure is not None:return failure
            response=self._business_response('discover')
            if response.get('data') is not None:
                profile=publication(self)
                response['data']['tool_publication']=profile
                response['data']['table_exploration']={'discovery_tool':'discover_data_inventory','search_tool':'search_data_catalog',
                    'description_tool':'describe_data_table','preset_adapters_are_not_the_full_catalog':True,
                    'declared_only_records_are_unavailable':True,
                    'native_sql_tools':[t for t in ['prepare_readonly_sql','execute_readonly_sql'] if t in profile['configured_tools']]}
                for service in response['data']['services']:
                    tools=sorted(SERVICE_TOOLS.get(service['id'],set()) & set(profile['configured_tools']))
                    service['published_tools']=sorted(SERVICE_TOOLS.get(service['id'],set()) & set(profile['published_tools']))
                    service['configured_tools']=tools
                    service['live_data_verified']=False
                    if service['id']=='network_model' and self.network_models is not None:
                        service['scope']='Seven registered scopes; native source topology, explicit demo_power_flow scenarios, optional display hierarchy and MCP chunk download. Demo assumptions and real operating readiness are separate.'
                        service['model_discovery_tool']='discover_network_models'
                    if not tools:
                        service['implementation']='not_configured'
                    elif service['id']=='operation' and tools==['list_object_metrics']:
                        service['implementation']='metadata_only'
            return response


    def find_business_objects(self, object_type, name=None, object_id=None, limit=20, offset=0, query=''):
        from grid_database.navigation_policy import navigate_business_objects
        return navigate_business_objects(
            self._business_response('find', object_type=object_type, name=name, object_id=object_id, limit=limit, offset=offset, query=query)
        )


    def get_business_object(self, object_ref):
        return self._business_response('get', object_ref=object_ref)


    def _business_response(self, operation, **kwargs):
        from data_gateway.source_errors import SourceError
        try:
            backend = self.metadata_database
        except SourceError as error:
            if error.reason != 'binding_unavailable':
                raise
            return result('unavailable', gaps=[gap(error.reason, str(error))])
        if backend is None:
            return result('unavailable', gaps=[gap('metadata_not_connected', 'Business object source is not configured')])
        from grid_database.domain.business import BusinessObjects
        from grid_database.database.source_access import DatabaseSourceAccess
        service = BusinessObjects(backend)
        handler = service.detail if operation == 'get' else getattr(service, operation)
        response = DatabaseSourceAccess(backend).response('business_' + operation, handler, **kwargs)
        if response['status'] == 'ok' and isinstance(response['data'], dict) and response['data'].get('gaps'):
            response['gaps'] = [gap(g['reason'], g['message']) for g in response['data']['gaps']]
            response['status'] = 'partial' if response['data'].get('object') else 'unavailable'
        return response

