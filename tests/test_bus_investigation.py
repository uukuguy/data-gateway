import asyncio
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from data_gateway.instance_context import InstanceContext
from epri_service_bus.investigation import Investigation

SERVICE='dcloud.bigdata.measure.ConMeasureHis'
METHOD='PwrgridConMeasure'
class Transport:
    def __init__(self):self.calls=0;self.fail=False
    def discover(self,timeout=None):return {SERVICE:{METHOD:'dcloud.bigdata.measure.MeasDataRequest'}}
    def invoke(self,service,method,payload,timeout=None):
        self.calls+=1
        from data_gateway.source_errors import SourceError
        if self.fail:raise SourceError('source_timeout','Synthetic timeout')
        mapping={}
        for obj in payload['ids']:
            mapping[json.dumps(obj)]=[{'time':t,'value':(t-payload['startTime'])/60000,'isNull':1}
                for t in range(payload['startTime'],payload['endTime']+1,60000)]
        return json.dumps({'code':200,'result':mapping}).encode()+b'\ndubbo>'

class InvestigationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        patcher=patch.dict(os.environ,{'DATA_GATEWAY_STATE_DIR':str(self.root/'state')});patcher.start();self.addCleanup(patcher.stop)
        self.path=self.root/'gateway.json';self.path.write_text(json.dumps({'measurement':{'mode':'dubbo_diagnostic'},
            'limits':{'cache_path':None,'max_output_points':4,'max_scan_points':100,'max_query_seconds':20},'data_environment':'synthetic'}))
        self.host=InstanceContext.from_file(self.path);self.transport=Transport();self.host._measurement=SimpleNamespace(transport=self.transport)
        self.service=Investigation(self.host)
        self.request={'ids':[{'sgDevId':'A'}],'measType':'P','startTime':'2026-01-01T00:00:00+00:00',
                      'endTime':'2026-01-01T00:05:00+00:00','interval':1,'timeSpace':1,'dataType':0,'dataSourceId':'synthetic'}
    def prepare(self):
        return self.service.prepare_measurement_query(SERVICE,METHOD,self.request,unit='MW',unit_evidence='synthetic fixture')['data']['query_ref']
    def fetch(self):
        query=self.prepare();previous=None
        while True:
            response=self.service.fetch_measurements(query,max_chunks=1,dataset_ref=previous)
            previous=response['data']['dataset_ref']
            if response['data']['next_offset'] is None:return previous
    def test_discovery_guidance_uses_current_provider_tools(self):
        data=self.service.discover_measurement_services()['data']
        self.assertEqual(data['metadata_discovery']['mode'],'confirmed_identifiers_or_authorized_catalog')
        self.assertFalse(data['data_scope']['latest_time_verified'])
        self.assertEqual(data['data_scope']['production_coverage'],'unknown')
        self.assertIn('selected conditions', data['data_scope']['empty_result_meaning'])
        self.assertIn('prepare_measurement_query',data['next_tools'])
        self.assertNotIn('list_source_tables',str(data['metadata_discovery']))

    def test_preflight_no_source_and_unit_requires_evidence(self):
        self.prepare();self.assertEqual(self.transport.calls,0)
        with self.assertRaises(ValueError):self.service.prepare_measurement_query(SERVICE,METHOD,self.request,unit='MW')
    def test_fetch_continuation_preserves_zero_and_immutable_ancestors(self):
        q=self.prepare();first=self.service.fetch_measurements(q,max_chunks=1)['data']['dataset_ref']
        initial=self.service.store.get(first)
        second=self.service.fetch_measurements(q,max_chunks=1,dataset_ref=first)['data']['dataset_ref']
        self.assertEqual(self.service.store.get(first),initial)
        rows=self.service.store.get(second)['data']['rows']
        self.assertEqual(len(rows),5);self.assertTrue(rows[0]['valid']);self.assertEqual(rows[0]['value'],0)
        before=self.transport.calls;self.service.fetch_measurements(q,dataset_ref=second);self.assertEqual(self.transport.calls,before)
    def test_empty_chunk_does_not_make_object_empty_across_pages(self):
        original = self.transport.invoke
        for empty_first in (True, False):
            with self.subTest(empty_first=empty_first):
                self.transport.calls = 0
                def invoke(service, method, payload, timeout=None):
                    response = original(service, method, payload, timeout)
                    if (self.transport.calls == 1) == empty_first:
                        return json.dumps({'code': 200, 'result': {
                            json.dumps(obj): [] for obj in payload['ids']
                        }}).encode() + b'\ndubbo>'
                    return response
                self.transport.invoke = invoke
                query = self.prepare()
                first = self.service.fetch_measurements(query, max_chunks=1)['data']['dataset_ref']
                initial = self.service.store.get(first)
                final = self.service.fetch_measurements(query, max_chunks=1, dataset_ref=first)['data']['dataset_ref']
                data = self.service.read_measurement_result(final)['data']
                self.assertGreater(data['row_count'], 0)
                self.assertEqual(data['metadata']['empty_objects'], [])
                self.assertEqual(self.service.store.get(first), initial)
                before = self.transport.calls
                self.service.fetch_measurements(query, dataset_ref=final)
                self.assertEqual(self.transport.calls, before)

    def test_other_query_and_provider_refs_rejected(self):
        ref=self.fetch();q=self.prepare()
        with self.assertRaises(ValueError):self.service.fetch_measurements(q,dataset_ref=ref)
        other=Investigation(self.host,'production-bus')
        with self.assertRaises(ValueError):other.read_measurement_result(ref)
    def test_failed_source_persisted_without_retry_or_false_complete(self):
        q=self.prepare();self.transport.fail=True;r=self.service.fetch_measurements(q,max_chunks=1)
        self.assertEqual(self.transport.calls,1)
        self.assertFalse(r['data']['metadata']['complete']);self.assertEqual(r['data']['failed_chunks'],[0])
        self.assertEqual(r['data']['source_status'],'error')
    def test_failed_first_chunk_survives_successful_continuation_and_restart(self):
        query = self.prepare()
        self.transport.fail = True
        first = self.service.fetch_measurements(query, max_chunks=1)['data']['dataset_ref']
        initial = self.service.store.get(first)
        self.transport.fail = False
        final = self.service.fetch_measurements(query, max_chunks=1, dataset_ref=first)
        data = final['data']
        self.assertEqual(self.transport.calls, 2)
        self.assertIsNone(data['next_offset'])
        self.assertEqual(data['failed_chunks'], [0])
        self.assertFalse(data['metadata']['complete'])
        self.assertEqual(final['status'], 'partial')
        self.assertGreater(data['row_count'], 0)
        self.assertEqual(self.service.store.get(first), initial)
        restarted = Investigation(self.host)
        reused = restarted.fetch_measurements(query, dataset_ref=data['dataset_ref'])
        self.assertEqual(self.transport.calls, 2)
        self.assertEqual(reused['status'], 'partial')
        self.assertEqual(reused['data']['failed_chunks'], [0])
        self.assertFalse(reused['data']['metadata']['complete'])
        self.assertEqual(reused['provenance']['source_access']['status'], 'not_attempted')
        plan = restarted.plan_measurement_exploration([query])['data']['plan_ref']
        coverage = restarted.read_measurement_exploration_coverage(plan, [data['dataset_ref']])['data']['queries'][0]
        self.assertEqual(coverage['status'], 'failed')
        self.assertEqual(coverage['failed_chunks'], [0])
        self.assertFalse(coverage['complete'])

    def test_successful_first_chunk_retained_when_final_chunk_fails(self):
        query = self.prepare()
        first = self.service.fetch_measurements(query, max_chunks=1)['data']['dataset_ref']
        initial = self.service.store.get(first)
        self.transport.fail = True
        final = self.service.fetch_measurements(query, max_chunks=1, dataset_ref=first)
        data = final['data']
        self.assertEqual(data['row_count'], len(initial['data']['rows']))
        self.assertEqual(data['failed_chunks'], [1])
        self.assertIsNone(data['next_offset'])
        self.assertFalse(data['metadata']['complete'])
        self.assertEqual(self.transport.calls, 2)
        self.service.assess_measurement_quality(data['dataset_ref'])
        self.service.summarize_measurements(data['dataset_ref'])
        self.service.fetch_measurements(query, dataset_ref=data['dataset_ref'])
        self.assertEqual(self.transport.calls, 2)
        self.assertEqual(self.service.store.get(first), initial)

    def test_discovery_failure_does_not_advance_or_invoke_measurements(self):
        from data_gateway.source_errors import SourceError
        query = self.prepare()
        with patch.object(self.transport, 'discover', side_effect=SourceError('source_timeout', 'Discovery timeout')):
            failed = self.service.fetch_measurements(query, max_chunks=1)
        data = failed['data']
        self.assertEqual(self.transport.calls, 0)
        self.assertEqual(data['next_offset'], 0)
        self.assertFalse(data['metadata']['complete'])
        self.assertEqual(failed['provenance']['source_access']['attempted_requests'], 0)
        self.assertIn('source_timeout', [g['reason'] for g in data['metadata']['gaps']])
        resumed = self.service.fetch_measurements(query, max_chunks=1, dataset_ref=data['dataset_ref'])
        self.assertEqual(self.transport.calls, 1)
        self.assertGreater(resumed['data']['next_offset'], 0)
        self.assertIn('source_timeout', [g['reason'] for g in resumed['data']['metadata']['gaps']])

    def test_analysis_rejects_combined_row_budget_before_loading_all_inputs(self):
        document={'kind':'dataset','data':{'rows':[None]*30000}}
        with patch.object(self.service.store,'get',return_value=document) as get:
            with self.assertRaises(ValueError):
                self.service.aggregate_measurements(['a','b','c'],{})
            self.assertEqual(get.call_count,2)

    def test_analysis_plan_resume_and_cancellation(self):
        ref=self.fetch();steps=[{'id':'stats','operation':'summarize','inputs':[ref]},
            {'id':'top','operation':'select','inputs':['$stats'],'options':{'sort':'mean','descending':True,'top_k':1}}]
        plan=self.service.prepare_measurement_analysis(steps)['data']['plan_ref']
        job=self.service.start_measurement_analysis(plan)['data']['job_ref']
        first=self.service.advance_measurement_analysis(job)['data'];self.assertEqual(first['next_step'],1);self.assertEqual(first['state'],'queued')
        restarted=Investigation(self.host)
        final=restarted.advance_measurement_analysis(job)['data'];self.assertEqual(final['state'],'succeeded')
        self.assertIn('top',final['outputs'])
        job=self.service.start_measurement_analysis(plan)['data']['job_ref'];self.service.cancel_measurement_analysis(job)
        self.assertEqual(self.service.advance_measurement_analysis(job)['data']['state'],'cancelled')
    def test_plan_rejects_forward_refs_and_code(self):
        with self.assertRaises(ValueError):self.service.prepare_measurement_analysis([{'id':'a','operation':'summarize','inputs':['$b']}])
        with self.assertRaises(ValueError):self.service.prepare_measurement_analysis([{'id':'a','operation':'eval','inputs':[]}])
    def test_exploration_and_overview_do_not_fetch_again(self):
        ref=self.fetch();query=self.service.store.get(ref)['data']['metadata']['query_ref']
        calls=self.transport.calls
        plan=self.service.plan_measurement_exploration([query])['data']['plan_ref']
        coverage=self.service.read_measurement_exploration_coverage(plan,[ref])['data']
        self.assertTrue(coverage['queries'][0]['complete'])
        overview=self.service.overview_measurements(ref,120)['data']['result_ref']
        rows=self.service.read_measurement_result(overview)['data']['rows']
        self.assertEqual(sum(r['count'] for r in rows),5)
        patterns=self.service.profile_measurement_patterns(ref,2)['data']['result_ref']
        self.assertTrue(self.service.read_measurement_result(patterns)['data']['rows'])
        self.assertEqual(self.transport.calls,calls)
        with self.assertRaises(ValueError):self.service.plan_measurement_exploration([query],max_requests=0)

    def test_result_paging_and_quality_chain(self):
        ref=self.fetch();r=self.service.read_measurement_result(ref,limit=2)['data'];self.assertEqual(r['next_offset'],2)
        quality=self.service.assess_measurement_quality(ref)['data']['result_ref']
        row=self.service.read_measurement_result(quality)['data']['rows'][0]
        self.assertEqual(row['coverage'],1)
        with self.assertRaises(ValueError):self.service.read_measurement_result(ref,limit=1001)

if __name__=='__main__':unittest.main()
