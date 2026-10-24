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
        return Gateway.from_file(path)
    def names(self,gateway):return {t.name for t in asyncio.run(create_server(gateway).list_tools())}
    def test_database_does_not_publish_disabled_bus_or_unconfigured_dataset_tools(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with sqlite3.connect(root/'data.sqlite') as c:c.execute('CREATE TABLE OBJECTS(ID TEXT)')
            gateway=self.gateway(root,data_backend='database',database={'driver':'sqlite','data_path':'data.sqlite','schemas':['main'],'source_id':'fixture'})
            names=self.names(gateway)
            self.assertNotIn('discover_measurement_services',names)
            self.assertNotIn('query_measurement_history',names)
            self.assertNotIn('get_operation_series',names)
            self.assertNotIn('get_network_snapshot',names)
            self.assertIn('query_source_records',names)
            self.assertIn('describe_data_table',names)
            caps=gateway.discover_data_capabilities()['data']
            self.assertEqual(set(caps['published_tools']),names)
            self.assertFalse(caps['service_bus']['enabled'])
    def test_database_measurements_publish_database_contract_not_bus_compatibility(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with sqlite3.connect(root/'data.sqlite') as c:c.execute('CREATE TABLE OBJECTS(ID TEXT)')
            gateway=self.gateway(root,data_backend='database',database={'driver':'sqlite','data_path':'data.sqlite','schemas':['main'],'source_id':'fixture'},
                database_series=[{'id':'grid','object_table':'main.OBJECTS','table_pattern':'main.SERIES_{year}','sample_seconds':60,'bucket_seconds':60,'value_column':'VALUE'}])
            names=self.names(gateway)
            self.assertIn('query_database_series',names)
            self.assertNotIn('query_source_series',names)
            self.assertNotIn('query_source_statistics',names)

    def test_enabled_bus_remains_discoverable_and_has_no_database_record_tools(self):
        with tempfile.TemporaryDirectory() as d:
            gateway=self.gateway(Path(d),measurement={'mode':'dubbo_diagnostic'})
            names=self.names(gateway)
            self.assertIn('discover_measurement_services',names)
            self.assertIn('query_measurement_history',names)
            self.assertNotIn('execute_data_query',names)
    def test_metadata_only_does_not_publish_database_observation_queries(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with sqlite3.connect(root/'metadata.sqlite') as c:c.execute('CREATE TABLE OBJECTS(ID TEXT)')
            gateway=self.gateway(root,metadata_database={'driver':'sqlite','metadata_path':'metadata.sqlite','schemas':['main'],'source_id':'fixture'})
            names=self.names(gateway)
            self.assertIn('get_business_object',names)
            self.assertNotIn('query_grid_weather',names)
            self.assertNotIn('get_metric_availability',names)
            self.assertNotIn('query_transfer_plans',names)
            services={s['id']:s for s in gateway.discover_business_services()['data']['services']}
            self.assertEqual(services['weather']['published_tools'],[])
            self.assertEqual(services['weather']['implementation'],'not_configured')
            self.assertEqual(services['operation']['implementation'],'metadata_only')
    def test_local_timeseries_keeps_generic_dataset_tools(self):
        with tempfile.TemporaryDirectory() as d:
            gateway=self.gateway(Path(d),datasets=[{'id':'x','backend':'local','path':'unused.json','object_name':'网','indicator':'负荷'}])
            names=self.names(gateway)
            self.assertIn('get_operation_series',names)
            self.assertIn('get_operation_statistics',names)
            self.assertNotIn('discover_measurement_services',names)
