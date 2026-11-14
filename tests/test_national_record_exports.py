import base64
import csv
import io
import json
import unittest
from epri_national_dispatch_bus.exports import MeasurementExports
import test_national_bus_provider as fixtures


class RecordExportTests(unittest.TestCase):
    setUp=fixtures.ProviderTests.setUp

    def test_completed_records_export_preserves_projection_and_source_codes(self):
        job=self.bus.prepare_records('SG_CON_PLANT_B',['ID','NAME'],domain='container',page_size=1)['job_id']
        self.bus.advance(job,max_pages=2)
        calls=len(self.calls)
        exports=MeasurementExports(self.tmp.name,self.bus.fingerprint,self.bus.measurements(),records=self.bus)
        export=exports.prepare(job,source_kind='records')['job_ref']
        done=exports.advance(export)
        self.assertEqual(done['state'],'succeeded')
        self.assertEqual(done['rows'],2)
        raw=base64.b64decode(exports.files.read(done['artifacts'][0]['artifact_id'])['data_base64'])
        rows=list(csv.DictReader(io.StringIO(raw.decode())))
        self.assertEqual(list(rows[0]),['ID','NAME','__source_codes'])
        self.assertEqual([row['ID'] for row in rows],['1','2'])
        self.assertEqual(json.loads(rows[0]['__source_codes'])['ID'],'1')
        report=json.loads(base64.b64decode(exports.files.read(done['report']['artifact_id'])['data_base64']))
        self.assertEqual(report['source']['query']['table'],'SG_CON_PLANT_B')
        self.assertEqual(report['source']['query']['columns'],['ID','NAME'])
        self.assertEqual(len(self.calls),calls)
        self.assertEqual(done['source_kind'],'records')

    def test_record_export_is_available_through_gateway_contract(self):
        import asyncio
        import os
        from pathlib import Path
        from unittest.mock import patch
        from mcp.shared.memory import create_connected_server_and_client_session
        from data_gateway.instance_context import InstanceContext
        from data_gateway.server import create_server
        root=Path(self.tmp.name)
        source_job=self.bus.prepare_records('SG_CON_PLANT_B',['ID','NAME'],domain='container',page_size=1)['job_id']
        self.bus.advance(source_job,max_pages=2)
        before=len(self.calls)
        contract=json.loads((Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus/contracts/national_file_delivery.json').read_text())
        contract['enabled']=True
        (root/'exports.json').write_text(json.dumps(contract))
        (root/'gateway.json').write_text(json.dumps({'toolset_sources':[str(root/'exports.json')],
            'tool_connections':{'epri-national-dispatch-bus':{**self.bus.config,'token_file':'unused'}}}))
        gateway=InstanceContext.from_file(root/'gateway.json')
        gateway.resource('epri-national-dispatch-bus',lambda:self.bus)
        with patch.dict(os.environ,{'DATA_GATEWAY_STATE_DIR':str(root/'state'),
                                   'DATA_GATEWAY_DIAGNOSTICS_PATH':str(root/'diagnostics.jsonl')}):
            server=create_server(gateway)
            async def run():
                async with create_connected_server_and_client_session(server) as session:
                    prepared=await session.call_tool('prepare_national_export',{'source_job_id':source_job,'source_kind':'records'})
                    self.assertFalse(prepared.isError,prepared)
                    job=prepared.structuredContent['data']['job_ref']
                    result=await session.call_tool('advance_national_export',{'job_id':job})
                    self.assertEqual(result.structuredContent['data']['state'],'succeeded',result)
                    self.assertEqual(result.structuredContent['data']['source_kind'],'records')
                    artifact=result.structuredContent['data']['report']['artifact_id']
                    downloaded=await session.call_tool('read_national_artifact',{'artifact_id':artifact})
                    report=json.loads(base64.b64decode(downloaded.structuredContent['data']['data_base64']))
                    self.assertEqual(report['source']['query']['columns'],['ID','NAME'])
            asyncio.run(run())
        self.assertEqual(len(self.calls),before)
