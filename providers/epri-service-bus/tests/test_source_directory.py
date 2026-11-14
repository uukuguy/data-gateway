import json
import tempfile
import unittest
from pathlib import Path
from epri_service_bus.model_sources import ModelSources
from epri_service_bus.source_directory import SourceDirectory
from epri_service_bus.measurement import SourceError

CONFIG={'prod':{'host':'bus.invalid','origin':'production','tables':{}}}
class Transport:
    def __init__(self): self.calls=[]; self.fail=False
    def _exchange(self, command, timeout=None):
        if self.fail: raise SourceError('source_timeout','offline')
        self.calls.append(command)
        request=json.loads(command.decode().split('.getDataListBySQL(',1)[1].split(')\r\n')[0])
        index=request['pageIndex']
        if request['tablenameeng']=='SG_SYS_MEAS_B':
            row={'MEAS_ID':'00002001','TABLE_NAME_ENG':'SG_DEV_GENERATOR_B' if index==1 else '', 'OBJ_ID':'1101' if index==1 else '', 'GEN_TYPE':'00000001','OWNER':'990100','NAME_CHN':'有功功率','DESCR':'有功功率(P)','MEAS_TYPE':2001}
        elif request['tablenameeng']=='SG_META_PROPERTY':
            row={'TABLE_NAME_ENG':'SG_DEV_X_B','PROPERTY_NAME_ENG':('ID' if index==1 else 'NAME'),'PROPERTY_NAME_CHN':('编码' if index==1 else '名称'),'DATA_TYPE':'VARCHAR'}
        else:
            row={'TABLE_NAME_ENG':('SG_DEV_X_B' if index==1 else 'SG_DEV_Y_B'),'TABLE_NAME_CHN':('设备甲' if index==1 else '设备乙'),'OBJECT_CODE':'0007'}
        cells={k:{'value':v} for k,v in row.items()}
        return json.dumps({'code':'200','data':{'count':2,'values':[cells]}}).encode()+b'\nelapsed: 1 ms.\ndubbo>'

class DirectoryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.transport=Transport()
        self.models=ModelSources(CONFIG,Path(self.temp.name),lambda c:self.transport)
        self.directory=SourceDirectory(self.models)
    def test_metadata_refresh_resumes_and_queries_offline(self):
        first=self.directory.refresh('prod','tables',page_size=1)
        self.assertEqual(first['next_page'],2)
        second=self.directory.refresh('prod','tables',page_size=1)
        self.assertTrue(second['complete'])
        self.transport.fail=True
        found=SourceDirectory(self.models).search('prod','tables',query='设备乙')
        self.assertEqual(found['objects'][0]['attributes']['OBJECT_CODE'],'0007')
        self.assertFalse(found['source_accessed'])
        self.assertIn('FROM SG_DB:SG_META_TABLE',self.transport.calls[0].decode())
    def test_fields_have_composite_keys_and_exact_table_filter(self):
        self.directory.refresh('prod','fields',page_size=1,max_pages=2)
        found=self.directory.search('prod','fields',table='SG_DEV_X_B')
        self.assertEqual(found['total'],2)
        self.assertEqual(len({r['object_id'] for r in found['objects']}),2)
        self.assertEqual(self.directory.search('prod','fields',table='OTHER')['total'],0)
    def test_bound_table_scope_and_field_counts_are_local(self):
        self.directory.refresh('prod','tables',page_size=1,max_pages=2)
        self.directory.refresh('prod','fields',page_size=1,max_pages=2)
        calls=len(self.transport.calls)
        found=self.directory.search('prod','tables',bound_tables=['SG_DEV_X_B'])
        self.assertEqual(found['total'],1);self.assertEqual(found['objects'][0]['field_count'],2)
        self.assertTrue(found['objects'][0]['field_count_complete'])
        self.assertEqual(self.directory.search('prod','tables',bound_tables=[])['total'],0)
        self.assertEqual(len(self.transport.calls),calls)

    def test_field_counts_switch_only_when_new_dictionary_generation_completes(self):
        self.directory.refresh('prod','tables',page_size=1,max_pages=2)
        self.directory.refresh('prod','fields',page_size=1,max_pages=2)
        self.assertEqual(self.directory.search('prod','tables',table='SG_DEV_X_B')['objects'][0]['field_count'],2)
        original=self.transport._exchange
        self.transport._exchange=lambda command,timeout=None:original(command,timeout).replace(b'SG_DEV_X_B',b'SG_DEV_Y_B') if b'SG_META_PROPERTY' in command else original(command,timeout)
        self.directory.refresh('prod','fields',page_size=1,max_pages=1,reset=True)
        self.assertEqual(self.directory.search('prod','tables',table='SG_DEV_X_B')['objects'][0]['field_count'],2)
        self.directory.refresh('prod','fields',page_size=1,max_pages=1)
        self.assertEqual(self.directory.search('prod','tables',table='SG_DEV_X_B')['objects'][0]['field_count'],0)
        self.assertEqual(self.directory.search('prod','tables',table='SG_DEV_Y_B')['objects'][0]['field_count'],2)

    def test_invalid_kind_and_identifier_do_not_invoke_source(self):
        for kind in ['SELECT *','unknown']:
            with self.assertRaises(ValueError):self.directory.refresh('prod',kind)
        with self.assertRaises(ValueError):self.directory.search('prod','fields',table="X';DELETE")
        self.assertEqual(self.transport.calls,[])
    def test_failed_refresh_retains_complete_snapshot(self):
        self.directory.refresh('prod','tables',page_size=1,max_pages=2)
        self.transport.fail=True
        with self.assertRaises(SourceError):self.directory.refresh('prod','tables',page_size=1,reset=True)
        found=self.directory.search('prod','tables')
        self.assertEqual(found['total'],2)
        self.assertTrue(found['tables'][0]['complete'])
        self.assertIn('source_timeout',found['tables'][0]['last_error'])
    def test_metadata_cache_independent_from_configured_business_tables(self):
        self.directory.refresh('prod','tables',page_size=1,max_pages=2)
        config=json.loads(json.dumps(CONFIG));config['prod']['tables']['EXAMPLE']={'service':'dcloud.model.common.ConModel','columns':['ID','NAME']}
        changed=ModelSources(config,Path(self.temp.name),lambda c:self.transport)
        self.assertEqual(SourceDirectory(changed).search('prod','tables')['total'],2)

    def test_object_type_code_links_tables_and_preserves_raw_cells(self):
        self.directory.refresh('prod','tables',page_size=1,max_pages=2)
        found=self.directory.search('prod','tables',object_code='0007')
        self.assertEqual(found['total'],2)
        self.assertEqual(found['objects'][0]['attributes']['SOURCE_CELLS']['OBJECT_CODE'],{'value':'0007'})
        self.assertEqual(self.directory.search('prod','tables',object_code='missing')['total'],0)
        with self.assertRaises(ValueError):self.directory.search('prod','fields',object_code='0007')

    def test_discovery_includes_cached_dictionary_progress_without_network(self):
        self.models.refresh_directory('prod','tables',page_size=1)
        self.transport.fail=True
        discovered=self.models.discover()['sources']['prod']['dictionaries']
        self.assertEqual(discovered['tables']['indexed_count'],1)
        self.assertEqual(discovered['tables']['reported_count'],2)
        self.assertFalse(discovered['tables']['complete'])
        self.assertEqual(discovered['fields']['indexed_count'],0)

    def test_short_nonterminal_page_cannot_mark_dictionary_complete(self):
        with self.assertRaises(SourceError):self.directory.refresh('prod','tables',page_size=200)
        state=self.directory.search('prod','tables')['tables'][0]
        self.assertFalse(state['complete'])
        self.assertEqual(state['indexed_count'],0)

    def test_metric_directory_preserves_context_and_infers_units_without_source_calls(self):
        self.directory.refresh('prod','metrics',page_size=1,max_pages=2)
        self.transport.fail=True
        found=self.directory.search('prod','metrics',metric_id='00002001')
        self.assertEqual(found['total'],2)
        self.assertEqual(len({r['object_id'] for r in found['objects']}),2)
        scoped=self.directory.search('prod','metrics',table='SG_DEV_GENERATOR_B',object_code='1101',metric_id='00002001')
        self.assertEqual(scoped['total'],1)
        unit=scoped['objects'][0]['unit_suggestion']
        self.assertEqual(unit['unit'],'MW')
        self.assertEqual(unit['basis'],'engineering_inference')
        self.assertFalse(found['source_accessed'])
        self.assertIn('SG_SYS_MEAS_B',self.transport.calls[0].decode())

    def test_metric_filter_does_not_accept_other_dictionary_kinds(self):
        with self.assertRaises(ValueError):self.directory.search('prod','fields',metric_id='00002001')

    def test_table_field_lookup_uses_local_expression_index(self):
        self.directory.refresh('prod','fields',max_pages=2,page_size=1)
        traced=[];original=self.directory._db
        from contextlib import contextmanager
        @contextmanager
        def tracing(source):
            with original(source) as db:
                db.set_trace_callback(traced.append)
                yield db
        self.directory._db=tracing
        self.transport.fail=True
        answer=self.directory.search('prod','fields',table='SG_DEV_X_B',limit=100)
        self.assertEqual(answer['total'],2)
        sql=next(q for q in traced if q.startswith('SELECT id,label,record'))
        with original('prod') as db:
            plan=' '.join(row['detail'] for row in db.execute('EXPLAIN QUERY PLAN '+sql))
        self.assertIn('directory_table_codes',plan)
        self.assertIn('<expr>=?',plan)
