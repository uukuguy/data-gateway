"""A provider's native bus connection must not replace the instance database."""
import asyncio
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from data_gateway.service import Gateway
from data_gateway.toolset_management import ToolsetManagement

SERVICE='dcloud.bigdata.measure.ConMeasureHis'
class BusTransport:
    def discover(self):return {SERVICE:{'PwrgridConMeasure':'dcloud.bigdata.measure.MeasDataRequest'}}
    def invoke(self,service,method,payload,timeout=None):
        assert service==SERVICE and method=='PwrgridConMeasure'
        return json.dumps({'code':200,'result':{json.dumps({'sgDevId':'synthetic-grid'}):[{'time':payload['startTime'],'value':7,'isNull':1}]}}).encode()+b'\ndubbo>'

class CoexistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        with sqlite3.connect(root/'data.sqlite') as db:
            db.execute('CREATE TABLE EXAMPLE(ID TEXT PRIMARY KEY)');db.execute("INSERT INTO EXAMPLE VALUES('synthetic-grid')")
        path=root/'gateway.json';path.write_text(json.dumps({'data_backend':'database','database':{'driver':'sqlite','data_path':'data.sqlite','schemas':['main'],'source_id':'synthetic'},'measurement':{'mode':'dubbo_diagnostic'},'tool_selection':{'toolsets':{'epri_service_discovery':True,'epri_measurement_data':True,'epri_test_measurements':True}},'limits':{'cache_path':None}}))
        self.gateway=Gateway.from_file(path)
        self.gateway.measurement=SimpleNamespace(transport=BusTransport())
        self.manager=ToolsetManagement(self.gateway,root/'state')

    def test_publishes_both_configured_providers(self):
        self.assertIn('query_source_records',self.manager.runtime.published)
        self.assertIn('discover_measurement_services',self.manager.runtime.published)
        self.assertIn('query_measurement_history',self.manager.runtime.published)
        self.assertNotIn('query_source_series',self.manager.runtime.published)
        self.assertEqual(self.gateway.catalog.settings.data_backend,'database')

    def test_native_bus_call_never_reads_database(self):
        async def run():
            with patch.object(self.gateway.database,'_catalog',side_effect=AssertionError('Bus must not query database')):
                result=await self.manager.runtime.call('discover_measurement_services',{})
                self.assertEqual(result.structuredContent['status'],'ok')
                result=await self.manager.runtime.call('query_measurement_history',{'service':SERVICE,'method':'PwrgridConMeasure','request':{'ids':[{'sgDevId':'synthetic-grid'}],'measType':'synthetic-metric','startTime':'2021-07-15T00:00:00+08:00','endTime':'2021-07-15T00:15:00+08:00','interval':1,'timeSpace':15,'dataType':0}})
                self.assertIsNotNone(result.structuredContent['data'],result.structuredContent)
                self.assertEqual(result.structuredContent['data']['record_count'],1)
            result=await self.manager.runtime.call('query_source_records',{'table':'main.EXAMPLE','columns':['ID'],'limit':1})
            self.assertEqual(result.structuredContent['status'],'ok')
        asyncio.run(run())

    def test_bus_provider_switch_does_not_disable_database(self):
        self.manager.set_activation(provider_id='epri-service-bus',enabled=False)
        self.assertNotIn('query_measurement_history',self.manager.runtime.published)
        self.assertIn('query_source_records',self.manager.runtime.published)
        self.manager.set_activation(provider_id='epri-service-bus',enabled=True)
        self.assertIn('query_measurement_history',self.manager.runtime.published)

if __name__=='__main__':unittest.main()
