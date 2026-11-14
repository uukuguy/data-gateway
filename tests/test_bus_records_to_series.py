"""Explicit saved-record conversion preserves identity, coverage and budgets."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from data_gateway.analysis_store import Store
from epri_service_bus.model_sources import ModelSources
from epri_service_bus.investigation import Investigation

class RecordConversionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.service=Investigation.__new__(Investigation)
        self.service.store=Store(Path(self.temp.name)/'store','fixture')
        self.service._models=ModelSources({'source':{'host':'fixture.invalid','origin':'production','data_environment':'historical_copy','tables':{}}},Path(self.temp.name)/'models')
        self.service._production_config={};self.service.source_fingerprint='fixture';self.service.max_seconds=10
        self.mapping={'source':'source','object_field':'ID','metric_field':'MEAS_TYPE','data_source_field':'DATASOURCE_ID',
            'time_field':'CREATE_TIME','value_fields':{'V00':0,'V01':60},'timezone':'Asia/Shanghai',
            'object_ids':['a'],'metric_id':'load','data_source_id':'agency','unit':'MW','unit_basis':'operator_configuration',
            'unit_evidence':'fixture unit declaration','mapping_evidence':'explicit fixture row timestamp plus slot seconds',
            'step_seconds':60,'start_time':'2020-06-30T23:59:00+08:00','end_time':'2020-07-01T00:01:00+08:00'}
    def save(self,**changes):
        fp=self.service.models.fingerprint('source')
        meta={'model_source_id':'source','model_source_fingerprint':fp,'source_fingerprint':'query-specific',
              'series_kind':'records','complete':True,'query_ref':'q','page_index':1,'page_size':100,'next_page':None,
              'source_reported_count':1,'truncated':False,'execution_location':'source'}
        meta.update(changes)
        return self.service.store.put('records',{'rows':[{'ID':'a','MEAS_TYPE':'load','DATASOURCE_ID':'agency','CREATE_TIME':'2020-06-30 23:59:00','V00':2,'V01':3}], 'metadata':meta})
    def convert(self,refs=None,mapping=None):
        return self.service.convert_bus_records_to_measurements(refs or [self.save()],mapping or self.mapping)
    def test_month_boundary_conversion_can_feed_statistics_and_features(self):
        result=self.convert();ref=result['data']['dataset_ref'];data=self.service.store.get(ref,'dataset')['data']
        self.assertEqual([r['value'] for r in data['rows']],[2,3]);self.assertTrue(data['metadata']['complete'])
        self.assertEqual(data['metadata']['data_environment'],'historical_copy')
        self.assertEqual(data['metadata']['unit_basis'],'operator_configuration')
        self.assertEqual(self.service.read_measurement_result(self.service.summarize_measurements(ref)['data']['result_ref'])['data']['rows'][0]['max'],3)
        self.assertTrue(self.service.accepts_source(data['metadata']['source_fingerprint']))
        plan=self.service.prepare_measurement_features([ref],{'mode':'duration','operator':'gt','threshold':1.0,'sample_semantics':'left_hold'})['data']['plan_ref']
        job=self.service.start_measurement_analysis(plan)['data']['job_ref']
        final=self.service.advance_measurement_analysis(job)['data']
        self.assertEqual(final['state'],'succeeded',final.get('error'))
        meta=self.service.store.get(final['outputs']['summary'])['data']['metadata']
        self.assertEqual(meta['data_environment'],'historical_copy')
        self.assertEqual(meta['unit_basis'],'operator_configuration')
    def test_partial_page_or_truncated_records_do_not_become_complete_series(self):
        for changes in ({'page_index':2},{'truncated':True},{'next_page':2,'complete':False}):
            with self.subTest(changes=changes):
                result=self.convert([self.save(**changes)])
                self.assertFalse(result['data']['metadata']['complete'])
                self.assertTrue(result['data']['metadata']['gaps'])
    def test_identity_duplicate_and_stale_source_rejected(self):
        for refs,mapping in [([self.save(),self.save()],self.mapping),([self.save()],{**self.mapping,'metric_id':'temperature'}),([self.save(model_source_fingerprint='old')],self.mapping)]:
            with self.subTest(mapping=mapping),self.assertRaises(ValueError):self.convert(refs,mapping)
    def test_unknown_mapping_fields_and_unknown_unit_rejected(self):
        for mapping in ({**self.mapping,'unit':''},{**self.mapping,'guess':True},{**self.mapping,'value_fields':{'V00':1}}):
            with self.subTest(mapping=mapping),self.assertRaises(ValueError):self.convert(mapping=mapping)
    def test_bound_tool_validates_mapping_and_returns_dataset_navigation(self):
        import asyncio,json
        from data_gateway.contracts import Settings
        from epri_service_bus import implementation as impl
        root=Path(__file__).resolve().parents[1]
        doc=json.loads((root/'src/data_gateway/assets/toolsets/defaults/epri_measurement_data.json').read_text())
        host=SimpleNamespace(catalog=SimpleNamespace(settings=Settings(service_bus_models=self.service.models.sources),root=Path(self.temp.name)),resource=lambda key,factory:self.service)
        tool=impl.load(host,doc)['epri_service_bus.implementation:convert_bus_records_to_measurements']
        result=asyncio.run(tool.run({'result_refs':[self.save()],'mapping':self.mapping}))
        self.assertEqual(result['status'],'ok',result)
        self.assertTrue(result['data']['dataset_ref'])
        self.assertFalse(result['data']['source_accessed'])
        self.assertEqual(result['provenance']['next_actions'][0]['tool'],'read_measurement_result')
