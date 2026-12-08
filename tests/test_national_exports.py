import base64
import csv
import io
import tempfile
import unittest


class NationalExportTests(unittest.TestCase):
    def test_paged_export_resumes_and_preserves_raw_quality(self):
        from epri_national_dispatch_bus.exports import MeasurementExports
        class Source:
            def status(self, job):return {'state':'succeeded','point_count':2,'data_coverage':'unknown','gaps':[{'reason':'coverage_unknown'}]}
            def read(self, job, cursor=None, limit=100):
                index=0 if cursor is None else 1
                return {'points':[{'series':'s','time':str(index),'value':'=1+2' if index==0 else '4','unit':'unknown','quality':'unknown','source_metadata':{'source_flag':1}}], 'next_cursor':'next' if index==0 else None}
        with tempfile.TemporaryDirectory() as folder:
            service=MeasurementExports(folder,'source-a',Source())
            job=service.prepare('source-job')['job_ref']
            first=service.advance(job,max_pages=1)
            self.assertEqual(first['state'],'queued')
            reopened=MeasurementExports(folder,'source-a',Source())
            last=reopened.advance(job,max_pages=1)
            self.assertEqual(last['state'],'succeeded')
            self.assertEqual(last['rows'],2)
            self.assertEqual(len(last['artifacts']),2)
            downloaded=reopened.files.read(last['artifacts'][0]['artifact_id'])
            rows=list(csv.DictReader(io.StringIO(base64.b64decode(downloaded['data_base64']).decode())))
            self.assertEqual(rows[0]['quality'],'unknown')
            self.assertEqual(rows[0]['value'],"'=1+2")
            self.assertEqual(last['gaps'],[{'reason':'coverage_unknown'}])
            with self.assertRaises(ValueError):MeasurementExports(folder,'source-b',Source()).status(job)
            inline = reopened.prepare('source-job', run_sync=True)
            self.assertEqual(inline['state'], 'succeeded')
            self.assertEqual(inline['rows'], 2)
            self.assertEqual(len(inline['artifacts']), 2)
            self.assertTrue(inline['report']['sha256'])


    def test_cancel_and_incomplete_source(self):
        from epri_national_dispatch_bus.exports import MeasurementExports
        class Source:
            state='running'
            def status(self,job):return {'state':self.state,'gaps':[]}
            def read(self,*args,**kwargs):raise AssertionError('cancelled export read source')
        with tempfile.TemporaryDirectory() as folder:
            source=Source();service=MeasurementExports(folder,'source',source)
            with self.assertRaises(ValueError):service.prepare('job')
            source.state='succeeded'
            job=service.prepare('job')['job_ref']
            service.cancel(job)
            self.assertEqual(service.advance(job)['state'],'cancelled')

    def test_export_tools_have_registered_native_schemas(self):
        from epri_national_dispatch_bus import implementation
        self.assertIn('national_file_delivery',implementation.GROUPS)
        names=implementation.GROUPS['national_file_delivery'][1]
        self.assertEqual(len(names),6)
        for name in names:
            tool=implementation.make_tool(getattr(implementation,name),name)
            self.assertIn('properties',tool.parameters)

    def test_negative_numbers_remain_numeric_and_text_formulas_escape(self):
        from epri_national_dispatch_bus.exports import csv_page
        rows=list(csv.DictReader(io.StringIO(csv_page([
            {'value':-12.5,'series':'-unsafe'}, {'value':' =1+2'},
            {'value':'-2.5e+3'}, {'value':'-1+2'}, {'value':'-2.5','series':'-2.5'}]).decode())))
        self.assertEqual(rows[0]['value'],'-12.5')
        self.assertEqual(rows[0]['series'],"'-unsafe")
        self.assertEqual(rows[1]['value'],"' =1+2")
        self.assertEqual(rows[2]['value'],'-2.5e+3')
        self.assertEqual(rows[3]['value'],"'-1+2")
        self.assertEqual(rows[4]['value'],'-2.5')
        self.assertEqual(rows[4]['series'],"'-2.5")

    def test_cursor_cycle_rejected_before_publishing_partition(self):
        from epri_national_dispatch_bus.exports import MeasurementExports
        class Source:
            def status(self,job): return {'state':'succeeded','point_count':10}
            def read(self,job,cursor=None,limit=1000):
                return {'points':[{'value':1}], 'next_cursor':{None:'a','a':'b','b':'a'}[cursor]}
        with tempfile.TemporaryDirectory() as folder:
            service=MeasurementExports(folder,'s',Source())
            job=service.prepare('source')['job_ref']
            service.advance(job,max_pages=2)
            with self.assertRaisesRegex(ValueError,'cursor'):
                service.advance(job)
            self.assertEqual(len(list(service.files.root.glob('*.data'))),2)
            self.assertEqual(service.status(job)['state'],'interrupted')

    def test_incomplete_result_does_not_publish_success(self):
        from epri_national_dispatch_bus.exports import MeasurementExports
        class Source:
            def status(self,job):return {'state':'succeeded','point_count':2}
            def read(self,*args,**kwargs):return {'points':[{'value':1}], 'next_cursor':None}
        with tempfile.TemporaryDirectory() as folder:
            service=MeasurementExports(folder,'s',Source())
            job=service.prepare('source')['job_ref']
            with self.assertRaisesRegex(ValueError,'count'):
                service.advance(job)
            self.assertEqual(service.status(job)['state'],'interrupted')
            self.assertEqual(len(list(service.files.root.glob('*.data'))),0)

    def test_expired_delivery_is_reported_unavailable(self):
        from unittest.mock import patch
        from epri_national_dispatch_bus.exports import MeasurementExports
        class Source:
            def status(self,job):return {'state':'succeeded','point_count':1}
            def read(self,*args,**kwargs):return {'points':[{'value':1}], 'next_cursor':None}
        with tempfile.TemporaryDirectory() as folder:
            service=MeasurementExports(folder,'s',Source())
            job=service.prepare('source')['job_ref']
            done=service.advance(job)
            with patch('data_gateway.file_artifacts.time.time', return_value=done['artifacts'][0]['expires_at']+1):
                status=service.status(job)
            self.assertEqual(status['state'],'unavailable')
            self.assertEqual(status['gaps'][0]['reason'],'artifact_unavailable')

    def test_mcp_export_download_hash_and_expired_status(self):
        import hashlib
        import json
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        import anyio
        from mcp.server.fastmcp import FastMCP
        from mcp.shared.memory import create_connected_server_and_client_session
        from epri_national_dispatch_bus import implementation
        class Source:
            def status(self,job):return {'state':'succeeded','point_count':1,'data_coverage':'unknown'}
            def read(self,*args,**kwargs):return {'points':[{'value':-2.5,'quality':'unknown'}], 'next_cursor':None}
        with tempfile.TemporaryDirectory() as folder:
            bus=SimpleNamespace(root=Path(folder),fingerprint='synthetic',measurements=lambda:Source())
            gateway=SimpleNamespace(catalog=SimpleNamespace(settings=SimpleNamespace(tool_connections={
                implementation.PROVIDER_ID:{'url':'http://unused','token_file':'unused','state_path':folder}})),
                resource=lambda key,factory:bus)
            contract=json.loads((Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus/contracts/national_file_delivery.json').read_text())
            server=FastMCP('synthetic-export')
            for tool in implementation.load(gateway,contract).values():
                server.add_tool(tool.fn,name=tool.name)
            async def run():
                async with create_connected_server_and_client_session(server) as session:
                    async def call(name,args):
                        reply=await session.call_tool(name,args)
                        self.assertFalse(reply.isError)
                        result=reply.structuredContent
                        self.assertNotEqual(result['status'],'error',result)
                        self.assertEqual(result['provenance']['source_requests'],0)
                        return result
                    prepared=await call('prepare_national_export',{'source_job_id':'synthetic'})
                    job=prepared['data']['job_ref']
                    done=await call('advance_national_export',{'job_id':job})
                    artifact=done['data']['artifacts'][0]
                    content=bytearray();offset=0
                    while True:
                        part=(await call('read_national_artifact',{'artifact_id':artifact['artifact_id'],'offset':offset,'limit':17}))['data']
                        content.extend(base64.b64decode(part['data_base64']))
                        offset=part['next_offset']
                        if offset is None:break
                    self.assertEqual(hashlib.sha256(content).hexdigest(),artifact['sha256'])
                    rows=list(csv.DictReader(io.StringIO(content.decode())))
                    self.assertEqual(len(rows),done['data']['rows'])
                    self.assertEqual(rows[0]['value'],'-2.5')
                    self.assertEqual(rows[0]['quality'],'unknown')
                    with patch('data_gateway.file_artifacts.time.time',return_value=artifact['expires_at']+1):
                        expired=await call('get_national_export',{'job_id':job})
                    self.assertEqual(expired['status'],'partial')
                    self.assertEqual(expired['data']['state'],'unavailable')
            anyio.run(run)

    def test_delivery_report_preserves_scope_gaps_and_partition_hashes(self):
        import json
        from epri_national_dispatch_bus.exports import MeasurementExports
        class Source:
            def status(self, job):
                return {'state':'succeeded','point_count':1,'expected_point_count':8760,
                        'query':{'object_ids':['fixture'],'sample_minutes':60,'data_source_id':'original-source'},
                        'unit':None,'business_quality':'unknown','data_coverage':'unknown',
                        'gaps':[{'reason':'coverage_unknown','message':'No coverage evidence'}]}
            def read(self,*args,**kwargs):return {'points':[{'value':1}], 'next_cursor':None}
        with tempfile.TemporaryDirectory() as folder:
            service=MeasurementExports(folder,'source',Source())
            job=service.prepare('source-job')['job_ref']
            done=service.advance(job)
            report=done['report']
            document=json.loads(base64.b64decode(service.files.read(report['artifact_id'])['data_base64']))
            self.assertEqual(document['source']['expected_point_count'],8760)
            self.assertEqual(document['source']['query']['data_source_id'],'original-source')
            self.assertIsNone(document['source']['unit'])
            self.assertEqual(document['source']['business_quality'],'unknown')
            self.assertEqual(document['source']['gaps'][0]['reason'],'coverage_unknown')
            self.assertEqual(document['partitions'][0]['sha256'],done['artifacts'][0]['sha256'])
            self.assertEqual(done['bytes'],report['size_bytes']+done['artifacts'][0]['size_bytes'])
            service.files._path(report['artifact_id'],'.data').unlink()
            self.assertEqual(service.status(job)['state'],'unavailable')

    def test_failed_report_publication_resumes_without_reading_source_page_again(self):
        from unittest.mock import patch
        from epri_national_dispatch_bus.exports import MeasurementExports
        class Source:
            reads=0
            def status(self,job):return {'state':'succeeded','point_count':1}
            def read(self,*args,**kwargs):
                self.reads+=1
                return {'points':[{'value':1}], 'next_cursor':None}
        with tempfile.TemporaryDirectory() as folder:
            source=Source();service=MeasurementExports(folder,'source',source)
            job=service.prepare('source-job')['job_ref']
            original=service.files.put
            def put(chunks,**kwargs):
                if kwargs['name']=='delivery-report.json':raise OSError('synthetic disk error')
                return original(chunks,**kwargs)
            with patch.object(service.files,'put',side_effect=put):
                with self.assertRaises(OSError):service.advance(job)
            reopened=MeasurementExports(folder,'source',source)
            done=reopened.advance(job,retry_interrupted=True)
            self.assertEqual(done['state'],'succeeded')
            self.assertEqual(source.reads,1)
            self.assertEqual(len(done['artifacts']),1)

    def test_report_counts_against_total_byte_budget(self):
        from epri_national_dispatch_bus.exports import MeasurementExports, csv_page
        class Source:
            def status(self,job):return {'state':'succeeded','point_count':1}
            def read(self,*args,**kwargs):return {'points':[{'value':1}], 'next_cursor':None}
        with tempfile.TemporaryDirectory() as folder:
            service=MeasurementExports(folder,'s',Source())
            job=service.prepare('source',max_bytes=len(csv_page([{'value':1}])))['job_ref']
            with self.assertRaisesRegex(ValueError,'budget'):
                service.advance(job)
            status=service.status(job)
            self.assertEqual(status['state'],'interrupted')
            self.assertEqual(status['rows'],1)
            self.assertIsNone(status['report'])

    def test_cancel_during_file_publication_removes_only_uncommitted_file(self):
        from unittest.mock import patch
        from epri_national_dispatch_bus.exports import MeasurementExports
        class Source:
            def status(self,job):return {'state':'succeeded','point_count':1}
            def read(self,*args,**kwargs):return {'points':[{'value':1}], 'next_cursor':None}
        for cancel_name, expected_files in [('part-000001.csv',0),('delivery-report.json',1)]:
            with self.subTest(cancel_name=cancel_name), tempfile.TemporaryDirectory() as folder:
                service=MeasurementExports(folder,'s',Source())
                job=service.prepare('source')['job_ref']
                original=service.files.put
                def put(chunks,**kwargs):
                    artifact=original(chunks,**kwargs)
                    if kwargs['name']==cancel_name:service.cancel(job)
                    return artifact
                with patch.object(service.files,'put',side_effect=put):
                    result=service.advance(job)
                self.assertEqual(result['state'],'cancelled')
                self.assertEqual(len(list(service.files.root.glob('*.data'))),expected_files)
                self.assertEqual(len(result['artifacts']),expected_files)

    def test_artifact_status_pages_are_bounded_and_keep_global_availability(self):
        from epri_national_dispatch_bus.exports import MeasurementExports
        class Source:
            def status(self,job):return {'state':'succeeded','point_count':3}
            def read(self,job,cursor=None,**kwargs):
                i=int(cursor or 0)
                return {'points':[{'value':i}], 'next_cursor':str(i+1) if i<2 else None}
        with tempfile.TemporaryDirectory() as folder:
            service=MeasurementExports(folder,'s',Source());job=service.prepare('source')['job_ref']
            done=service.advance(job,max_pages=3)
            first=service.status(job,artifact_limit=1)
            second=service.status(job,artifact_offset=first['next_artifact_offset'],artifact_limit=2)
            self.assertEqual(first['artifact_count'],3)
            self.assertEqual(len(first['artifacts']),1)
            self.assertEqual(first['artifacts']+second['artifacts'],done['artifacts'])
            self.assertIsNone(second['next_artifact_offset'])
            service.files.discard(done['artifacts'][-1]['artifact_id'])
            self.assertEqual(service.status(job,artifact_limit=1)['state'],'unavailable')
            for kwargs in ({'artifact_limit':101},{'artifact_offset':-1},{'artifact_limit':True}):
                with self.assertRaises(ValueError):service.status(job,**kwargs)
