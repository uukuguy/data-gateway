"""Data operations owned by this toolset."""
from data_gateway.contracts import gap, result



class Operations:
    def get_network_topology_view(self,scope_id,level=None,selected_object_id=None,voltage_min_kv=None,
                                  node_offset=0,edge_offset=0,limit=200,expected_view_ref=None):
        return self._model_response('view',scope_id=scope_id,level=level,selected_object_id=selected_object_id,
            voltage_min_kv=voltage_min_kv,node_offset=node_offset,edge_offset=edge_offset,limit=limit,expected_view_ref=expected_view_ref)


    def open_network_model_view(self, model_ref=None, **arguments):
        return self._model_response('open_view', model_ref=model_ref, **arguments)


    def locate_network_model_objects(self, view_ref, objects, expected_model_revision):
        return self._model_response('locate_objects', view_ref=view_ref, objects=objects,
                                    expected_model_revision=expected_model_revision)


    def read_network_model_view(self, view_ref, stream, cursor=None, limit=200):
        return self._model_response('read_view', view_ref=view_ref, stream=stream, cursor=cursor, limit=limit)


    def discover_network_models(self, detail=False):
        return self._model_response('discover', detail=detail)


    def inspect_network_model(self, scope_id, selection_profile=None, boundary_policy='retain_external_stub', model_time=None,
                              purpose='topology',scenario=None,target_format='pandapower',refresh_source=False):
        return self._model_response('inspect', scope_id=scope_id,selection_profile=selection_profile,
                                    boundary_policy=boundary_policy,model_time=model_time,purpose=purpose,scenario=scenario,target_format=target_format,
                                    refresh_source=refresh_source)


    def build_network_model(self, scope_id, target_format='pandapower', selection_profile=None,
                            boundary_policy='retain_external_stub', model_time=None, purpose='topology',scenario=None,
                            refresh_source=False, expected_model_revision=None):
        return self._model_response('build',scope_id=scope_id,target_format=target_format,
            selection_profile=selection_profile,boundary_policy=boundary_policy,model_time=model_time,purpose=purpose,scenario=scenario,
            refresh_source=refresh_source,expected_model_revision=expected_model_revision)


    def get_network_model_job(self, job_ref):
        return self._model_response('job',job_ref=job_ref)


    def get_network_model_artifact(self, artifact_ref):
        return self._model_response('artifact',artifact_ref=artifact_ref)


    def read_network_model_artifact(self, artifact_ref, offset=0, length=196608, expected_sha256=None):
        return self._model_response('read', artifact_ref=artifact_ref, offset=offset, length=length,
                                    expected_sha256=expected_sha256)


    def get_network_connectivity(self, station_refs, at_time=None, max_lines=20):
        from data_gateway.instance_data_sources import call_binding_failure, captured_backends
        with captured_backends(self) as held:
            failure=call_binding_failure(held)
            if failure is not None:return failure
            if held.metadata is None:
                return result('unavailable', gaps=[gap('metadata_not_connected', 'Model source is not configured')])
            from grid_database.domain.network import NetworkConnectivity
            from grid_database.database.source_access import DatabaseSourceAccess
            service = NetworkConnectivity(held.metadata, timeout=self.limits.max_query_seconds)
            response = DatabaseSourceAccess(held.metadata).response('network_connectivity', service.query,
                station_refs=station_refs, at_time=at_time, max_lines=max_lines)
            if response['status'] == 'ok':
                response['status'] = 'partial'
                response['gaps'] = [gap(g['reason'], g['message']) for g in response['data']['gaps']]
            return response


    def _model_response(self, operation, **arguments):
        from data_gateway.source_errors import SourceError
        try:
            models = self.network_models
        except SourceError as error:
            if error.reason != 'binding_unavailable':
                raise
            return result('unavailable', gaps=[gap(error.reason, str(error))])
        if models is None:
            return result('unavailable', gaps=[gap('model_service_not_configured','Network model service is not configured')])
        from grid_database.database.source_access import DatabaseSourceAccess
        backend = models.backend
        response = DatabaseSourceAccess(backend).response('network_model_'+operation,
            getattr(models, operation), **arguments)
        data = response.get('data') or {}
        if response['status']=='ok' and operation in {'inspect','job','open_view'} and data.get('state') == 'failed':
            response['status'] = 'error'
            error = data.get('error', {})
            response['gaps'] = [gap(error.get('reason', 'model_job_failed'), error.get('message', 'Model task failed'))]
        if response['status']=='ok' and (operation == 'artifact' or data.get('inspection')):
            quality=data.get('inspection', data).get('quality',{})
            if quality.get('demo_only'):
                response['status']='partial'
                response['gaps']=[gap('demo_assumptions','Explicit demo scenario only; parameters/states/injections include declared synthetic assumptions. Read demo-assumptions.json; not validated operating results.')]
            elif not quality.get('power_flow_ready',False):
                response['status']='partial'
                response['gaps']=[gap('model_not_calculation_ready','Topology artifact; inspect quality and excluded source equipment before use')]
        return response

