"""Data operations owned by this toolset."""
from data_gateway.contracts import gap, result



class Operations:
    def describe_source_table(self, table):
        from data_gateway.instance_data_sources import call_binding_failure, captured_backends
        from grid_database.database.source_access import DatabaseSourceAccess
        with captured_backends(self) as held:
            failure=call_binding_failure(held)
            if failure is not None:return failure
            backend=held.metadata
            if backend is None:
                return result('unavailable', gaps=[gap('metadata_not_connected', 'Database metadata is not configured')])
            backend.require_physical_table(table)
            return DatabaseSourceAccess(backend).response('database_table_schema', backend.describe_table, table=table)


    def query_source_records(self, table, columns=None, filters=None, query='', order_by=None, limit=20, offset=0):
        from data_gateway.instance_data_sources import call_binding_failure, captured_backends
        with captured_backends(self) as held:
            failure=call_binding_failure(held)
            if failure is not None:return failure
            if self.record_provider_id is None and self.catalog.settings.data_backend=='database':
                self.database
            if self.record_provider_id is None:
                return result('unavailable', gaps=[gap('source_not_connected', 'Record provider access is not configured')])
            return self.providers.execute(self.record_provider_id, 'records.query',
                table=table, columns=columns, filters=filters, query=query, order_by=order_by, limit=limit, offset=offset)


    def search_data_catalog(self, query='', limit=20, offset=0, readable_only=False):
        from grid_database.navigation_policy import navigate_data_catalog
        return navigate_data_catalog(
            self._exploration('search', query=query, limit=limit, offset=offset, readable_only=readable_only)
        )


    def describe_data_table(self, table):
        return self._exploration('describe', table=table)


    def prepare_data_query(self, request):
        return self._exploration('prepare', request=request)


    def execute_data_query(self, request, expected_query_ref=None):
        return self._exploration('query', request=request, expected_query_ref=expected_query_ref)


    def profile_data_table(self, table, columns, filters=None, sample_rows=100):
        return self._exploration('profile', table=table, columns=columns, filters=filters, sample_rows=sample_rows)


    def check_data_relation(self, left_table, left_field, right_table, right_field, sample_rows=50):
        return self._exploration('check_relation', left_table=left_table, left_field=left_field,
                                 right_table=right_table, right_field=right_field, sample_rows=sample_rows)


    def discover_data_capabilities(self):
        from data_gateway.instance_data_sources import call_binding_failure, captured_backends
        from data_gateway.tool_profiles import publication
        with captured_backends(self) as held:
            failure=call_binding_failure(held)
            if failure is not None:return failure
            database,metadata=held.database,held.metadata
            profile=publication(self)
            providers=self.providers.describe()
            live=database or metadata
            if live is not None:
                for item in providers:
                    if item.get('provider_id')!='database.primary':continue
                    origin,driver=live.origin,live.driver.name
                    synthetic=origin=='synthetic'
                    item['origin']=origin
                    item['source_id']=live.source_id
                    item['driver']=driver
                    item['kind']='synthetic' if synthetic else driver
                    item['label']='合成数据源' if synthetic else {'sqlite':'SQLite 数据库后端','dameng':'达梦 数据库后端'}.get(driver,item.get('label'))
            from data_gateway.exploration_guidance import guidance
            backend=database or metadata
            cache_on = getattr(self, 'limits', None) is not None and self.limits.cache_path is not None and backend is not None and backend.driver.name in {'sqlite', 'dameng'}
            return result('ok', {'autonomous_exploration':guidance(backend,profile['configured_tools'],aggregate_cache=cache_on) if backend else None,
                'data_backend': self.catalog.settings.data_backend,
                'providers': providers,
                'agent_discovery':{'tool':'discover_gateway','arguments':{}},
                'agent_contract':{'tool':'describe_gateway_contract','arguments':{}},
                **profile,
                'database_driver': database.driver.name if database else None,
                'metadata_provider': 'database:' + metadata.driver.name if metadata else 'not_connected',
                'metadata_tools': [name for name in ['describe_source_table','search_data_catalog','discover_data_inventory'] if name in profile['configured_tools']],
                'record_tool': 'query_source_records' if database else None,
                'semantic_exploration_tools': [name for name in ['search_data_catalog','describe_data_table','prepare_data_query','execute_data_query','profile_data_table','check_data_relation','prepare_readonly_sql','execute_readonly_sql'] if name in profile['configured_tools']],
                'database_series': [m.model_dump(mode='json') for m in self.catalog.settings.database_series] if database else [],
                'database_series_tool': 'query_database_series' if 'query_database_series' in profile['configured_tools'] else None,
                'series_statistics': ['min','max','mean','count','above_count','above_days'],
                'live_data_verified': False,
                'arbitrary_sql':False,'arbitrary_sql_semantics':'Unrestricted DDL/DML is disabled; native read-only SQL availability is in autonomous_exploration.sql_execution',
                'source_series_requires_explicit_mapping': bool(database)})


    def _exploration(self, operation, **kwargs):
        from grid_database.database.source_access import DatabaseSourceAccess
        from grid_database.database.exploration import Exploration
        from grid_database.domain.semantic_catalog import SemanticCatalog
        from data_gateway.instance_data_sources import call_binding_failure, captured_backends
        with captured_backends(self) as held:
            failure=call_binding_failure(held)
            if failure is not None:return failure
            backend = held.database or held.metadata
            if backend is None:
                return result('unavailable', gaps=[gap('source_not_connected', 'Database exploration is not configured')])
            from data_gateway.tool_profiles import publication
            # publication reads the database property; the capture above keeps that on this backend.
            semantic = SemanticCatalog(backend,self.catalog.settings.database_series,published_tools=publication(self)['configured_tools'])
            cache_path = None
            if getattr(self, 'limits', None) is not None and self.limits.cache_path is not None:
                cache_path = (self.catalog.root / self.limits.cache_path).resolve().with_name('table-aggregates.sqlite3')
            service = semantic if operation in {'search', 'describe'} else Exploration(backend, cache_path)
            response = DatabaseSourceAccess(backend).response('semantic_exploration_' + operation, getattr(service, operation), **kwargs)
            if response['status'] == 'ok':
                data = response['data']
                if operation in {'prepare', 'query'}:
                    data['semantic_context'] = []
                    for item in data['tables']:
                        description = semantic.describe(item['table_ref'])
                        # Include fields used by the query, including filter and join keys.
                        request = kwargs['request']
                        refs = set(request.get('columns', [])) | set(request.get('group_by', []))
                        refs.update(request.get('join_key_check') or [])
                        refs.update(x['field'] for x in request.get('filters', []))
                        refs.update(x['field'] for x in request.get('aggregates', []))
                        for join in request.get('joins', []):
                            refs.update([join['left'], join['right']])
                        if not request.get('columns') and not request.get('aggregates'):
                            refs.update(data['outputs'])
                        description['columns'] = [c for c in description['columns'] if item['alias']+'.'+c['name'] in refs]
                        data['semantic_context'].append({'alias':item['alias'], **description})
                elif operation == 'profile':
                    description = semantic.describe(kwargs['table'])
                    description['columns'] = [c for c in description['columns'] if c['name'].casefold() in {str(x).casefold() for x in kwargs['columns']}]
                    data['semantic_context'] = description
                elif operation == 'check_relation':
                    data['semantic_context'] = []
                    for side in ['left', 'right']:
                        description = semantic.describe(kwargs[side+'_table'])
                        description['columns'] = [c for c in description['columns'] if c['name'].casefold() == kwargs[side+'_field'].casefold()]
                        data['semantic_context'].append({'side':side, **description})
                if (data.get('truncated') or data.get('metadata_search_complete') is False
                        or data.get('metadata_complete') is False):
                    response['status'] = 'partial'
                    response['gaps'] = [gap('bounded_exploration', 'Result or metadata is incomplete. Inspect returned scope and metadata_gaps')]
            return response

