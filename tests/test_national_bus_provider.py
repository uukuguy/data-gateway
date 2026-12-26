import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus/src'))
from epri_national_dispatch_bus.operations import NationalBus

class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.calls=[]
        def call(request,timeout):
            self.calls.append(request)
            params=request['params'];page=params.get('pageIndex',1)
            if request['method']=='getDataListBySQL':
                sql=params['sql']
                if 'SG_META_PROPERTY' in sql: vals=[{'PROPERTY_NAME_ENG':{'value':v}} for v in ['ID','NAME','VALUE']]
                elif 'COUNT(' in sql: vals=[{'N':{'value':3}}]
                elif 'SG_META_TABLE' in sql: vals=[{'TABLE_NAME_ENG':{'value':'SG_CON_PLANT_B'},'TABLE_NAME_CHN':{'value':'Fixture'},'OBJECT_CODE':{'value':'fixture'}}]
                else: vals=[{'ID':{'value':'table-fixture'},'NAME':{'value':'Fixture'}}]
                return {'success':True,'body':json.dumps({'code':'200','data':{'count':len(vals),'values':vals}})}
            vals=[{'ID':{'code':str(page),'value':str(page)},'NAME':{'value':'Fixture'}}]
            return {'success':True,'body':json.dumps({'code':'200','data':{'count':2,'values':vals}})}
        self.bus=NationalBus({'url':'http://fixture','source_fingerprint':'fixture-v1','state_path':self.tmp.name},call=call)

    def test_discovery_does_not_contact_source(self):
        r=self.bus.discover();self.assertEqual(r['provider_id'],'epri-national-dispatch-bus');self.assertEqual(self.calls,[])
        self.assertEqual(r['organization_model'],'not_authorized')

    def test_directory_query_is_bounded_and_quotes_names(self):
        self.bus.search_directory('tables',query="O'Brien",limit=3)
        p=self.calls[-1]['params'];self.assertEqual(p['pageSize'],3);self.assertIn("O''Brien",p['sql'])

    def test_short_record_query_inlines_first_page_and_legacy_prepare_stays_queued(self):
        from epri_national_dispatch_bus.implementation import _query_step
        args = {'table': 'SG_CON_PLANT_B', 'columns': ['ID', 'NAME'], 'domain': 'container', 'page_size': 1}
        legacy = _query_step(self.bus, 'prepare_records', args)
        self.assertEqual(legacy['state'], 'queued')
        self.assertNotIn('rows', legacy)
        response = _query_step(self.bus, 'prepare_records', {**args, 'wait_seconds': 2, 'inline_limit': 1})
        self.assertEqual(response['state'], 'succeeded')
        self.assertEqual(response['rows'][0]['ID'], '1')
        page = self.bus.read(response['job_id'], cursor=response['next_cursor'], limit=1)
        self.assertEqual(page['rows'][0]['ID'], '2')

    def test_long_poll_returns_on_background_completion(self):
        from unittest.mock import Mock, patch
        from epri_national_dispatch_bus.implementation import _query_step
        service = Mock()
        service.status.side_effect = [
            {'job_id': 'job', 'state': 'running', 'background_running': True},
            {'job_id': 'job', 'state': 'succeeded', 'stored_rows': 1},
        ]
        service.read.return_value = {'rows': [{'ID': 'one'}], 'source_codes': [{}], 'next_cursor': None}
        with patch('epri_national_dispatch_bus.implementation.sleep') as pause:
            response = _query_step(service, 'status', {'job_id': 'job', 'wait_seconds': 20, 'inline_limit': 1})
        pause.assert_called_once_with(0.5)
        self.assertEqual(response['state'], 'succeeded')
        self.assertEqual(response['rows'], [{'ID': 'one'}])

    def test_large_in_filter_resumes_with_one_job_and_one_result_cursor(self):
        values = [f'id-{index:04d}' for index in range(1000)]
        query = self.bus.prepare_records('SG_CON_PLANT_B', ['ID', 'NAME'],
                                         filters=[{'field': 'ID', 'op': 'in', 'value': values}])
        job = query['job_id']
        first = self.bus.advance(job, max_pages=1)
        self.assertEqual(first['state'], 'paused')
        page = self.bus.read(job, limit=1)
        restarted = NationalBus(self.bus.config, call=self.bus.call)
        restarted.advance(job, max_pages=8)
        final = restarted.advance(job)
        self.assertEqual(final['state'], 'succeeded')
        self.assertEqual(final['reported_count'], 10)
        remaining = restarted.read(job, cursor=page['next_cursor'], limit=2000)
        self.assertEqual(len(remaining['rows']), 9)
        sql = [request['params']['sql'] for request in self.calls if 'SG_CON_PLANT_B WHERE' in request['params'].get('sql', '')]
        self.assertEqual(len(sql), 10)
        self.assertTrue(all(statement.count("'id-") == 100 for statement in sql))

    def test_model_records_infers_registered_domain_and_accepts_equality_list(self):
        table = 'SG_CON_PLANT_B'
        plain = self.bus.query_model_records('container', table, ['ID', 'NAME'], filters={'ID': 'one'}, page_size=1)
        inferred = self.bus.query_model_records(None, table, ['ID', 'NAME'],
                                                filters=[{'field': 'ID', 'op': 'eq', 'value': 'one'}], page_size=1)
        self.assertEqual(plain['rows'], inferred['rows'])

    def test_cancel_second_record_page_preserves_checkpoint(self):
        job = self.bus.prepare_records('SG_CON_PLANT_B', ['ID', 'NAME'], domain='container', page_size=1)['job_id']
        self.bus.advance(job, max_pages=1)
        first = self.bus.read(job)['rows']
        self.assertEqual(len(first), 1)
        original = self.bus.call
        returned = []

        def cancel_on_return(request, timeout):
            response = original(request, timeout)
            self.bus.cancel(job)
            returned.append(True)
            return response

        self.bus.call = cancel_on_return
        self.assertEqual(self.bus.advance(job, max_pages=1)['state'], 'cancelled')
        restarted = NationalBus(self.bus.config, call=cancel_on_return)
        self.assertEqual(restarted.advance(job, retry_failed=True)['state'], 'cancelled')
        self.assertEqual(restarted.read(job)['rows'], first)
        self.assertEqual(returned, [True])

    def test_record_job_survives_restart_and_pages_result(self):
        p=self.bus.prepare_records('SG_CON_PLANT_B',['ID','NAME'],domain='container',page_size=1)
        j=p['job_id'];self.bus.advance(j,max_pages=1)
        restarted=NationalBus(self.bus.config,call=self.bus.call)
        r=restarted.advance(j,max_pages=1);self.assertEqual(r['state'],'succeeded')
        self.assertEqual(r['task']['kind'],'record_query')
        self.assertEqual(r['task']['progress']['completed'],2)
        self.assertIsNone(r['task']['progress']['total'])
        first=restarted.read(j,limit=1);second=restarted.read(j,cursor=first['next_cursor'],limit=1)
        self.assertNotEqual(first['rows'][0]['ID'],second['rows'][0]['ID'])

    def test_aggregate_is_generated_and_bounded(self):
        r=self.bus.prepare_records('SG_CON_PLANT_B',[],aggregates=[{'function':'count','column':'*','alias':'N'}])
        self.bus.advance(r['job_id']);self.assertIn('COUNT(*) AS N',self.calls[-1]['params']['sql'])

    def test_arbitrary_sql_and_write_functions_not_exposed(self):
        with self.assertRaises(ValueError):self.bus.prepare_records('SG_CON_PLANT_B; DROP X',['ID'])
        with self.assertRaises(ValueError):self.bus.prepare_records('SG_CON_PLANT_B',[],aggregates=[{'function':'delete','column':'*','alias':'N'}])

    def test_failed_job_requires_explicit_retry(self):
        job=self.bus.prepare_records('SG_CON_PLANT_B',['ID'],domain='container')['job_id']
        def failure(*args):raise TimeoutError()
        self.bus.call=failure;self.assertEqual(self.bus.advance(job)['state'],'failed')
        self.assertEqual(self.bus.status(job)['task']['recovery'],'explicit_retry')
        self.assertEqual(self.bus.advance(job)['state'],'failed')
        self.assertEqual(self.bus.status(job)['task']['recovery'],'explicit_retry')

    def test_cancelled_job_does_not_fetch(self):
        job=self.bus.prepare_records('SG_CON_PLANT_B',['ID'],domain='container')['job_id']
        self.bus.cancel(job);before=len(self.calls);self.assertEqual(self.bus.advance(job)['state'],'cancelled');self.assertEqual(len(self.calls),before)

    def test_projected_duplicate_names_are_not_dropped(self):
        original=self.bus.call
        def call(req,timeout):
            if req['method']=='getDataList':
                return {'success':True,'body':json.dumps({'code':'200','data':{'count':2,'values':[{'NAME':{'value':'Same name'}}]}})}
            return original(req,timeout)
        self.bus.call=call
        job=self.bus.prepare_records('SG_CON_PLANT_B',['NAME'],domain='container',page_size=1)['job_id']
        result=self.bus.advance(job,max_pages=2)
        self.assertEqual(result['state'],'succeeded')
        self.assertEqual(len(self.bus.read(job)['rows']),2)

    def test_aggregate_alias_id_does_not_become_record_identity(self):
        original=self.bus.call
        def call(req,timeout):
            if 'COUNT(' in req.get('params',{}).get('sql',''):
                rows=[{'NAME':{'value':name},'ID':{'value':1}} for name in ['group-a','group-b']]
                return {'success':True,'body':json.dumps({'code':'200','data':{'count':2,'values':rows}})}
            return original(req,timeout)
        self.bus.call=call
        job=self.bus.prepare_records('SG_CON_PLANT_B',['NAME'],group_by=['NAME'],aggregates=[{'function':'count','column':'*','alias':'ID'}])['job_id']
        result=self.bus.advance(job)
        self.assertEqual(result['state'],'succeeded')
        self.assertEqual(len(self.bus.read(job)['rows']),2)

    def test_search_directory_metrics_flags_table_object_conflict(self):
        original=self.bus.call
        def call(req,timeout):
            if req['method']=='getDataListBySQL' and 'SG_SYS_MEAS_B' in req['params'].get('sql',''):
                rows=[
                    {'MEAS_ID':{'value':'51032001'},'TABLE_NAME_ENG':{'value':'SG_DEV_GENERATOR_B'},'OBJ_ID':{'value':'0101'},'GEN_TYPE':{'value':'0'},'OWNER':{'value':'0'},'NAME_CHN':{'value':'含低压分布式口径发受电有功功率'},'DESCR':{'value':''},'MEAS_TYPE':{'value':'2001'}},
                    {'MEAS_ID':{'value':'21032001'},'TABLE_NAME_ENG':{'value':'SG_CON_PWRGRID_B'},'OBJ_ID':{'value':'0101'},'GEN_TYPE':{'value':'0'},'OWNER':{'value':'0'},'NAME_CHN':{'value':'全口径发受电力'},'DESCR':{'value':''},'MEAS_TYPE':{'value':'2001'}},
                ]
                return {'success':True,'body':json.dumps({'code':'200','data':{'count':2,'values':rows}})}
            return original(req,timeout)
        self.bus.call=call
        res=self.bus.search_directory('metrics',query='发受')
        by_id={r['MEAS_ID']:r for r in res['rows']}
        self.assertTrue(by_id['51032001']['catalog_table_mismatch'])
        self.assertEqual(by_id['51032001']['expected_object_table'],'SG_CON_PWRGRID_B')
        self.assertEqual(by_id['51032001']['recommended_measurement_method'],'PwrgridConMeasure')
        self.assertEqual(by_id['51032001']['measurement_method'],'PwrgridConMeasure')
        self.assertNotIn('拒绝',by_id['51032001']['conflict_note'])
        self.assertNotIn('table_object_conflict',by_id['21032001'])

class RegistrationTests(unittest.TestCase):
    def test_native_toolsets_register_and_execute_through_gateway(self):
        from data_gateway.instance_context import InstanceContext
        from data_gateway.toolset_runtime import ToolsetRuntime
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            paths=[str(p) for p in (root/'providers/epri-national-dispatch-bus/contracts').glob('*.json')]
            config=Path(tmp)/'gateway.json'
            config.write_text(json.dumps({'toolset_sources':paths,'tool_connections':{'epri-national-dispatch-bus':{
              'url':'http://fixture','token_file':str(Path(tmp)/'token'),'state_path':str(Path(tmp)/'state'),'source_fingerprint':'fixture'}}}))
            runtime=ToolsetRuntime(InstanceContext.from_file(config))
            self.assertEqual(len(runtime.published), 21)
            self.assertTrue({'lookup_national_dictionary', 'sample_national_measurement_windows'} <= runtime.published)
            async def run():
                reply=await runtime.call('discover_national_bus',{})
                self.assertEqual(reply.structuredContent['status'],'ok')
                self.assertEqual(reply.structuredContent['provenance']['source_requests'],0)
                self.assertFalse(reply.structuredContent['provenance']['source_accessed'])
                self.assertEqual(reply.structuredContent['data']['provider_id'],'epri-national-dispatch-bus')
                model = (await runtime.call('get_national_grid_model', {})).structuredContent
                self.assertEqual(model['provenance']['source_requests'], 0)
                self.assertEqual(model['data']['families']['line']['parameter_tables'], ['SG_DEV_ACLINE_P'])
                bad=await runtime.call('prepare_national_query',{'table':'INVALID;DROP','columns':['ID']})
                self.assertEqual(bad.structuredContent['status'],'error')
            asyncio.run(run())
