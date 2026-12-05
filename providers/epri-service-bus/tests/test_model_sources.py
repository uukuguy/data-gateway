import json
from pathlib import Path
import tempfile
import unittest

from epri_service_bus.model_sources import ModelSources
from epri_service_bus.measurement import SourceError

SERVICE='dcloud.model.dev.GenerateDevModel'
TABLE='SG_DEV_GENERATOR_B'
CONFIG={'production':{'host':'production.invalid','port':20880,'origin':'production','tables':{
 TABLE:{'service':SERVICE,'columns':['ID','NAME','ST_ID']}}}}

class Transport:
    def __init__(self):self.calls=[];self.fail=False
    def _exchange(self,command,timeout=None):
        if self.fail:raise SourceError('source_timeout','timeout')
        self.calls.append(command)
        req=json.loads(command.decode().split('.getDataList(',1)[1].split(')\r\n',1)[0])
        rows=[{'ID':{'code':'A','value':'A'},'NAME':{'code':'Alpha','value':'Alpha'}}]
        if req['pageIndex']>1:rows=[{'ID':{'code':'B','value':'B'},'NAME':{'code':'Beta','value':'Beta'}}]
        return json.dumps({'code':'200','data':{'count':2,'values':rows},'message':'执行成功'}).encode()+b'\nelapsed: 1 ms.\ndubbo>'

class ModelTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.transport=Transport();self.service=ModelSources(CONFIG,Path(self.temp.name),lambda config:self.transport)
    def test_query_decodes_cells_and_preserves_dictionary_codes(self):
        data=self.service.query('production',TABLE,columns=['ID','NAME'],page_size=1)
        self.assertEqual(data['rows'],[{'ID':'A','NAME':'Alpha'}])
        self.assertEqual(data['source_cells'][0]['ID']['code'],'A')
        self.assertEqual(data['next_page'],2)
        self.assertEqual(data['origin'],'production')
    def test_rejects_incomplete_page_before_reported_end(self):
        with self.assertRaisesRegex(SourceError, "page length"):
            self.service.query("production", TABLE, page_size=2)

    def test_code_only_reference_preserves_identity_and_marks_missing_translation(self):
        cells={'ID':{'code':'A'},'NAME':{'code':'Alpha','value':'Alpha'},'ST_ID':{'code':'station-A'}}
        class CodeOnlyTransport:
            def _exchange(self,command,timeout=None):
                return json.dumps({'code':'200','data':{'count':1,'values':[cells]}}).encode()+b'\ndubbo>'
        service=ModelSources(CONFIG,Path(self.temp.name),lambda config:CodeOnlyTransport())
        page=service.query('production',TABLE,page_size=1)
        self.assertEqual(page['rows'][0]['ID'],'A')
        self.assertEqual(page['rows'][0]['ST_ID'],'station-A')
        self.assertNotIn('value',page['source_cells'][0]['ST_ID'])
        self.assertEqual(page['cell_decoding']['code_only_fields'],{'ID':1,'ST_ID':1})
        built=service.refresh('production',TABLE,page_size=1)
        self.assertTrue(built['complete'])
        cached=service.search('production',table=TABLE)['objects'][0]
        self.assertEqual(cached['source_codes']['ST_ID'],'station-A')
        self.assertEqual(cached['object_id'],'A')
        self.assertEqual(cached['missing_translation_fields'],['ID','ST_ID'])

    def test_absent_value_without_valid_source_code_remains_protocol_error(self):
        for cell in [{},{'code':None},{'code':''}]:
            class InvalidCellTransport:
                def _exchange(self,command,timeout=None):
                    return json.dumps({'code':'200','data':{'count':1,'values':[{'ID':{'code':'A','value':'A'},'NAME':cell}]}}).encode()+b'\ndubbo>'
            service=ModelSources(CONFIG,Path(self.temp.name),lambda config:InvalidCellTransport())
            with self.subTest(cell=cell),self.assertRaises(SourceError):
                service.query('production',TABLE,page_size=1)

    def test_service_scope_filters_only_local_bound_object_tables(self):
        config=json.loads(json.dumps(CONFIG));other='SG_ORG_DCC_B'
        config['production']['tables'][other]={'service':'dcloud.model.common.OrgModel','columns':['ID','NAME']}
        models=ModelSources(config,Path(self.temp.name),lambda c:self.transport)
        for table in [TABLE,other]:models.refresh('production',table,max_pages=2,page_size=1)
        calls=len(self.transport.calls);found=models.search('production',service=SERVICE)
        self.assertEqual(found['total'],2);self.assertEqual({r['table'] for r in found['objects']},{TABLE})
        self.assertEqual([r['table'] for r in found['tables']],[TABLE]);self.assertEqual(len(self.transport.calls),calls)

    def test_rejects_unconfigured_table_and_sql_before_network(self):
        for kwargs in [dict(table='SECRET'),dict(table=TABLE,columns=['ID;DELETE']),dict(table=TABLE,filters=[{'field':'ID','op':'sql','value':'1=1'}]),dict(table=TABLE,page_size=True)]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):self.service.query('production',**kwargs)
        self.assertEqual(self.transport.calls,[])
    def test_structured_filter_quotes_value(self):
        self.service.query('production',TABLE,filters=[{'field':'ID','op':'eq','value':"a'b"}],page_size=1)
        command=self.transport.calls[-1].decode();self.assertIn("ID='a''b'",command)
    def test_discovery_and_search_do_not_contact_source(self):
        self.assertIn('production',self.service.discover()['sources'])
        result=self.service.search('production',query='Alpha')
        self.assertEqual(result['objects'],[])
        self.assertEqual(self.transport.calls,[])
    def test_refresh_bounded_resume_and_restart_offline_search(self):
        first=self.service.refresh('production',TABLE,max_pages=1,page_size=1)
        self.assertFalse(first['complete']);self.assertEqual(first['next_page'],2)
        before=len(self.transport.calls)
        indexed=self.service.search('production',query='Alpha')
        self.assertEqual(len(indexed['objects']),1);self.assertEqual(len(self.transport.calls),before)
        second=self.service.refresh('production',TABLE,max_pages=1,page_size=1)
        self.assertTrue(second['complete']);self.assertEqual(second['indexed_count'],2)
        restarted=ModelSources(CONFIG,Path(self.temp.name),lambda c:(_ for _ in ()).throw(AssertionError('no network')))
        self.assertEqual(len(restarted.search('production',query='Beta')['objects']),1)
    def test_failure_keeps_index_and_cursor(self):
        self.service.refresh('production',TABLE,max_pages=1,page_size=1)
        self.transport.fail=True
        with self.assertRaises(SourceError):self.service.refresh('production',TABLE,max_pages=1,page_size=1)
        status=self.service.search('production')['tables'][0]
        self.assertEqual(status['next_page'],2);self.assertEqual(status['indexed_count'],1)
        self.assertIn('source_timeout',status['last_error'])
    def test_source_configuration_changes_do_not_reuse_index(self):
        self.service.refresh('production',TABLE,max_pages=1,page_size=1)
        changed=json.loads(json.dumps(CONFIG));changed['production']['host']='other.invalid'
        other=ModelSources(changed,Path(self.temp.name),lambda c:self.transport)
        self.assertEqual(other.search('production')['objects'],[])
    def test_disabling_source_keeps_cached_directory(self):
        self.service.refresh('production',TABLE,max_pages=1,page_size=1)
        changed=json.loads(json.dumps(CONFIG));changed['production']['enabled']=False
        offline=ModelSources(changed,Path(self.temp.name),lambda c:(_ for _ in ()).throw(AssertionError('no network')))
        self.assertEqual(len(offline.search('production',query='Alpha')['objects']),1)
        with self.assertRaises(SourceError):offline.query('production',TABLE)
    def test_source_error_and_invalid_pages_are_not_empty_success(self):
        replies=[{'code':'401','message':'bad','data':{}}, {'code':'200','data':{'count':1,'values':[]}},
                 {'code':'200','data':{'count':1,'values':[{'ID':{}}]}}]
        for reply in replies:
            with self.subTest(reply=reply):
                self.transport._exchange=lambda *a,**k:json.dumps(reply).encode()+b'\ndubbo>'
                with self.assertRaises(SourceError):self.service.query('production',TABLE,page_size=1)
    def test_completed_index_survives_failed_replacement(self):
        self.service.refresh('production',TABLE,max_pages=2,page_size=1)
        original=self.service.search('production')['tables'][0]
        self.service.refresh('production',TABLE,max_pages=1,page_size=1)
        self.transport.fail=True
        with self.assertRaises(SourceError):self.service.refresh('production',TABLE,max_pages=1,page_size=1)
        cached=self.service.search('production')
        self.assertEqual(len(cached['objects']),2)
        self.assertTrue(cached['tables'][0]['complete'])
        self.assertEqual(cached['tables'][0]['updated_at'],original['updated_at'])

    def test_directory_keeps_source_codes_for_composable_references(self):
        original=self.transport._exchange
        def coded(*args,**kwargs):
            raw=original(*args,**kwargs)
            packet=json.loads(raw.split(b'\nelapsed:',1)[0])
            packet['data']['values'][0]['ST_ID']={'code':'station-id','value':'station-name'}
            return json.dumps(packet).encode()+b'\ndubbo>'
        self.transport._exchange=coded
        self.service.refresh('production',TABLE,max_pages=1,page_size=1)
        item=self.service.search('production')['objects'][0]
        self.assertEqual(item['attributes']['ST_ID'],'station-name')
        self.assertEqual(item['source_codes']['ST_ID'],'station-id')

    def test_empty_model_config_is_independent(self):
        self.assertEqual(ModelSources({},Path(self.temp.name)).discover()['sources'],{})


class BindingTests(unittest.TestCase):
    def test_model_configuration_does_not_replace_measurement(self):
        from data_gateway.contracts import Settings
        settings=Settings(measurement={'mode':'dubbo_diagnostic','host':'test.invalid','port':2030},service_bus_models=CONFIG)
        self.assertEqual(settings.measurement.host,'test.invalid')
        self.assertEqual(settings.service_bus_models['production']['host'],'production.invalid')
    def test_models_lazy_so_bad_or_absent_model_source_does_not_break_measurements(self):
        from data_gateway.contracts import Settings
        from epri_service_bus.investigation import Investigation
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as root:
            settings=Settings(measurement={'mode':'dubbo_diagnostic'},service_bus_models={'invalid':{}},data_environment='synthetic')
            service=Investigation(SimpleNamespace(catalog=SimpleNamespace(settings=settings,root=Path(root))))
            self.assertIsNotNone(service.native.measurement)
            with self.assertRaises(ValueError):service.discover_bus_models()
    def test_bad_model_config_not_reported_ready_but_measurements_still_ready(self):
        from data_gateway.contracts import Settings
        from data_gateway.instance_context import InstanceContext
        from data_gateway.catalog import Catalog
        from epri_service_bus import implementation
        with tempfile.TemporaryDirectory() as folder:
            host=InstanceContext(Catalog(Settings(measurement={'mode':'dubbo_diagnostic'},service_bus_models={'bad':{}}),Path(folder)))
            path=Path(__file__).resolve().parents[3]/'src/data_gateway/assets/toolsets/defaults/epri_service_discovery.json'
            bindings=implementation.load(host,json.loads(path.read_text()))
            self.assertEqual(bindings['epri_service_bus.implementation:discover_bus_models'].meta['data-gateway/availability']['status'],'not_configured')
            test_path=path.with_name('epri_test_measurements.json')
            bindings.update(implementation.load(host,json.loads(test_path.read_text())))
            self.assertEqual(bindings['epri_service_bus.implementation:discover_measurement_services'].meta['data-gateway/availability']['status'],'configured')

    def test_measurement_environment_is_explicit_and_in_artifact_namespace(self):
        from data_gateway.contracts import Settings
        from data_gateway.catalog import Catalog
        from data_gateway.instance_context import InstanceContext
        from epri_service_bus.investigation import Investigation
        with tempfile.TemporaryDirectory() as folder:
            def service(environment):
                settings=Settings(measurement={'mode':'dubbo_diagnostic','source_environment':environment},limits={'cache_path':None})
                return Investigation(InstanceContext(Catalog(settings,Path(folder))))
            test=service('test');production=service('production')
            self.assertNotEqual(test.source_fingerprint,production.source_fingerprint)
            request={'ids':[{'sgDevId':'A'}],'measType':'P','startTime':'2026-01-01T00:00:00+00:00','endTime':'2026-01-01T00:01:00+00:00','interval':1,'timeSpace':1}
            prepared=test.prepare_measurement_query('dcloud.bigdata.measure.ConMeasureHis','PwrgridConMeasure',request)
            self.assertEqual(prepared['data']['metadata']['source_environment'],'test')

    def test_bindings_and_contracts_include_local_directory_operations(self):
        from epri_service_bus import implementation
        for name in ['discover_bus_models','query_bus_model_records','search_bus_catalog','refresh_bus_catalog']:
            self.assertIn(name,implementation.INVESTIGATION_NAMES)
            self.assertTrue(callable(getattr(implementation,name)))

if __name__=='__main__':unittest.main()
