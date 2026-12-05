import asyncio
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from data_gateway.service import Gateway
from data_gateway.server import create_server

class ToolProfileTests(unittest.TestCase):
    def gateway(self,root,**settings):
        path=root/'config.json';path.write_text(json.dumps({'limits':{'cache_path':None},**settings}))
        if settings.get('data_backend')=='database':
            from tests.binding_fixture import write_saved_binding
            write_saved_binding(root, settings.get('database'))
        return Gateway.from_file(path)
    def names(self,gateway):
        from data_gateway.gateway_contracts import GatewayContracts
        from data_gateway.tool_profiles import publication
        from tests.binding_fixture import isolated_state
        with isolated_state(gateway.catalog.root, f'state-{id(gateway)}'):
            tools=asyncio.run(create_server(gateway).list_tools())
        service=GatewayContracts(tools,publication(gateway))
        names={t.name for t in tools}
        for name in names:
            contract=service.describe(tool_name=name)
            self.assertTrue(contract['semantic_contracts'])
            for binding in contract['input_bindings'].values():
                self.assertTrue(all(b['tool'] in names for b in binding['candidates']))
        return names
    def test_database_publishes_bus_and_dataset_contracts_without_claiming_configuration(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with sqlite3.connect(root/'data.sqlite') as c:c.execute('CREATE TABLE OBJECTS(ID TEXT)')
            gateway=self.gateway(root,data_backend='database',database={'driver':'sqlite','data_path':'data.sqlite','schemas':['main'],'source_id':'fixture'})
            names=self.names(gateway)
            self.assertNotIn('discover_measurement_services',names)
            self.assertNotIn('get_operation_series',names)
            self.assertNotIn('get_network_snapshot',names)
            self.assertIn('query_source_records',names)
            self.assertIn('prepare_readonly_sql',names)
            self.assertIn('execute_readonly_sql',names)
            caps=gateway.discover_data_capabilities()['data']
            self.assertEqual(set(caps['published_tools']),names)
            self.assertFalse(caps['service_bus']['enabled'])
    def test_database_measurements_keep_the_full_contract(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with sqlite3.connect(root/'data.sqlite') as c:c.execute('CREATE TABLE OBJECTS(ID TEXT)')
            gateway=self.gateway(root,data_backend='database',database={'driver':'sqlite','data_path':'data.sqlite','schemas':['main'],'source_id':'fixture'},
                database_series=[{'id':'grid','object_table':'main.OBJECTS','table_pattern':'main.SERIES_{year}','sample_seconds':60,'bucket_seconds':60,'value_column':'VALUE'}])
            names=self.names(gateway)
            self.assertIn('query_database_series',names)
            self.assertNotIn('query_source_series',names)
            self.assertNotIn('query_source_statistics',names)

    def test_enabled_bus_publishes_without_database_backend(self):
        with tempfile.TemporaryDirectory() as d:
            gateway=self.gateway(Path(d),measurement={'mode':'dubbo_diagnostic'},
                tool_selection={'toolsets':{'epri_test_measurements':True}})
            names=self.names(gateway)
            self.assertIn('discover_measurement_services',names)
            self.assertIn('query_measurement_history',names)
            self.assertNotIn('execute_readonly_sql',names)
    def test_metadata_only_publishes_observation_contracts_but_marks_unconfigured(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with sqlite3.connect(root/'metadata.sqlite') as c:c.execute('CREATE TABLE OBJECTS(ID TEXT)')
            gateway=self.gateway(root,metadata_database={'driver':'sqlite','metadata_path':'metadata.sqlite','schemas':['main'],'source_id':'fixture'})
            names=self.names(gateway)
            self.assertIn('get_business_object',names)
            self.assertNotIn('query_grid_weather',names)
            self.assertNotIn('query_transfer_plans',names)
            self.assertFalse(gateway.discover_data_capabilities()['data']['autonomous_exploration']['sql_execution']['sql_text_supported'])
            self.assertFalse(gateway.describe_data_table('OBJECTS')['data']['data_access']['native_sql']['available'])
            services={s['id']:s for s in gateway.discover_business_services()['data']['services']}
            self.assertNotIn('query_grid_weather',services['weather']['published_tools'])
            self.assertEqual(services['weather']['configured_tools'],[])
            self.assertEqual(services['weather']['implementation'],'not_configured')
            self.assertEqual(services['operation']['implementation'],'metadata_only')
    def test_local_timeseries_keeps_generic_dataset_tools(self):
        with tempfile.TemporaryDirectory() as d:
            gateway=self.gateway(Path(d),datasets=[{'id':'x','backend':'local','path':'unused.json','object_name':'网','indicator':'负荷'}],
                toolset_sources=['python:data_gateway.grid_toolsets:load'] + [str(Path(__import__('data_gateway').__file__).parent / 'assets/toolsets/examples' / (name+'.json')) for name in ('catalog','series','snapshot')])
            names=self.names(gateway)
            self.assertIn('get_operation_series',names)
            self.assertIn('get_operation_statistics',names)
            self.assertIn('find_operation_data',names)
            self.assertNotIn('discover_measurement_services',names)

    def test_dameng_capability_discovery_does_not_require_a_live_connection(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            gateway=self.gateway(root,data_backend='database',database={'driver':'dameng','credentials_file':'connection.json','schemas':['SG_DATACENTER'],'source_id':'offline-dameng'})
            with patch.object(gateway.database,'_catalog',side_effect=AssertionError('Discovery must not probe the live database')):
                response=gateway.discover_data_capabilities()
            self.assertEqual(response['status'],'ok')
            self.assertEqual(response['data']['database_driver'],'dameng')
            self.assertEqual(response['data']['autonomous_exploration']['inventory']['status'],'not_scanned')
            self.assertFalse(response['data']['autonomous_exploration']['sql_execution']['sql_text_supported'])

    def test_unconfigured_tool_is_absent_from_the_client_catalog(self):
        with tempfile.TemporaryDirectory() as d:
            gateway=self.gateway(Path(d))
            server=create_server(gateway)
            async def check():
                self.assertNotIn('discover_network_models',{t.name for t in await server.list_tools()})
                with self.assertRaisesRegex(Exception,'Unknown tool'):
                    await server.call_tool('discover_network_models',{})
            asyncio.run(check())

    def test_source_modes_share_the_entire_tool_contract(self):
        from data_gateway.tool_profiles import ALL_TOOLS,publication
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with sqlite3.connect(root/'data.sqlite') as db:db.execute('CREATE TABLE OBJECTS(ID TEXT)')
            modes=[{}, {'measurement':{'mode':'dubbo_diagnostic'}},
                {'data_backend':'database','database':{'driver':'sqlite','data_path':'data.sqlite'}},
                {'data_backend':'database','database':{'driver':'sqlite','data_path':'data.sqlite','origin':'synthetic'}},
                {'data_backend':'database','database':{'driver':'dameng','credentials_file':'absent.json','schemas':['SG_DATACENTER']}}]
            contracts=[]
            for settings in modes:
                if 'database' in settings: settings['database']['source_id']='test-source'
                gateway=self.gateway(root,**settings)
                from tests.binding_fixture import isolated_state
                with isolated_state(root, f'state-{id(gateway)}'):
                    tools=asyncio.run(create_server(gateway).list_tools())
                contracts.append({t.name:(t.inputSchema,t.outputSchema) for t in tools})
                profile=publication(gateway)
                self.assertTrue(set(contracts[-1]) <= set(ALL_TOOLS))
                platform={'discover_gateway','describe_gateway_contract','discover_business_services','discover_data_capabilities','check_gateway_contract'}
                self.assertFalse(any(item.get('status')=='not_configured' and name in contracts[-1] and name not in platform for name,item in profile['tool_availability'].items()))
                if settings.get('database',{}).get('origin')=='synthetic':
                    self.assertEqual(profile['label'],'合成数据源')
            shared=set.intersection(*(set(item) for item in contracts))
            for contract in contracts[1:]:
                for name in shared:self.assertEqual(contract[name],contracts[0][name])
