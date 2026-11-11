import asyncio
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from data_gateway.default_installation import sources
from data_gateway.instance_context import InstanceContext
from data_gateway.toolset_management import ToolsetManagement

class DatabaseContextTests(unittest.TestCase):
    def test_database_tools_do_not_construct_legacy_gateway_or_bus(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with sqlite3.connect(root/'data.sqlite') as db:
                db.execute('CREATE TABLE ITEMS(ID TEXT)');db.execute("INSERT INTO ITEMS VALUES('SYN-1')")
            path=root/'gateway.json';path.write_text(json.dumps({'data_backend':'database','database':{'driver':'sqlite','data_path':'data.sqlite','source_id':'synthetic','schemas':['main']},'measurement':{'mode':'dubbo_diagnostic','host':'must-not-connect.invalid'},'source_metadata':{'directory':'absent'},'toolset_sources':[p for p in sources() if not Path(p).stem.startswith('epri_')],'limits':{'cache_path':None}}))
            host=InstanceContext.from_file(path)
            with patch('data_gateway.service.Gateway.__init__',side_effect=AssertionError('Legacy Gateway created')),patch('epri_service_bus.measurement.MeasurementHistoryService.__init__',side_effect=AssertionError('Bus created')):
                manager=ToolsetManagement(host,root/'state')
                context=host.resource('grid-default',lambda:None)
                self.assertEqual(type(context).__module__,'grid_database.context')
                self.assertEqual(context.catalog.settings.measurement.mode,'disabled')
                self.assertIsNone(context.catalog.settings.source_metadata)
                self.assertFalse(hasattr(context,'query_measurement_history'))
                response=asyncio.run(manager.runtime.call('query_source_records',{'table':'main.ITEMS','columns':['ID'],'limit':1}))
                self.assertEqual(response.structuredContent['status'],'ok')
                marker=object();context._model_marker=marker;cache=context.cache
                doc=manager.export_contract(registration_id='default.source_records')
                for tool in doc['tools']:
                    if tool['name']=='query_source_records':tool['name']='database_rows'
                manager.publish_contract(doc)
                self.assertIs(host.resource('grid-default',lambda:None),context)
                self.assertIs(context.cache,cache);self.assertIs(context._model_marker,marker)
                response=asyncio.run(manager.runtime.call('database_rows',{'table':'main.ITEMS','columns':['ID'],'limit':1}))
                self.assertEqual(response.structuredContent['status'],'ok')

    def test_business_helpers_are_provider_owned(self):
        from data_gateway.weather_services import WeatherServices
        from data_gateway.object_metrics import ObjectMetrics
        from data_gateway.transfer_plans import TransferPlans
        self.assertEqual(WeatherServices.__module__,'grid_database.domain.weather_services')
        self.assertEqual(ObjectMetrics.__module__,'grid_database.domain.object_metrics')
        self.assertEqual(TransferPlans.__module__,'grid_database.domain.transfer_plans')
