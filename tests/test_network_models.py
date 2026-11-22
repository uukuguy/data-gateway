import base64
import hashlib
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.network_models import NetworkModels


class NetworkModelsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root/'source.sqlite'
        with sqlite3.connect(self.db) as c:
            c.executescript('''
            CREATE TABLE SG_CON_PWRGRID_B(ID TEXT PRIMARY KEY,NAME TEXT,PARENT_ID TEXT);
            INSERT INTO SG_CON_PWRGRID_B VALUES('0101990100','国家电网',NULL),('0101990101','华北电网','0101990100');
            CREATE TABLE SG_CON_SUBSTATION_B(ID TEXT PRIMARY KEY,NAME TEXT,PG_ID TEXT);
            INSERT INTO SG_CON_SUBSTATION_B VALUES('s1','站1','0101990101'),('s2','站2','0101990101');
            CREATE TABLE SG_CON_PLANT_B(ID TEXT PRIMARY KEY,NAME TEXT,CONNECTIVE_PG_ID TEXT);
            CREATE TABLE SG_DEV_ACLINE_B(ID TEXT PRIMARY KEY,NAME TEXT,START_ST_ID TEXT,END_ST_ID TEXT,VOLTAGE_TYPE INTEGER,LENGTH TEXT);
            INSERT INTO SG_DEV_ACLINE_B VALUES('l','线路','s1','s2',1003,'12');
            CREATE TABLE SG_DEV_ACLINEEND_B(ID TEXT PRIMARY KEY,NAME TEXT,LINE_ID TEXT,ST_ID TEXT);
            INSERT INTO SG_DEV_ACLINEEND_B VALUES('e1','端1','l','s1'),('e2','端2','l','s2');
            CREATE TABLE SG_CON_PWRGRID_R_TOPO(ID TEXT PRIMARY KEY,FIRST_NODE_ID TEXT,SECOND_NODE_ID TEXT);
            INSERT INTO SG_CON_PWRGRID_R_TOPO VALUES('e1','n1',NULL),('e2','n2',NULL);
            CREATE TABLE SG_CON_PWRGRID_P_NODE(ID TEXT PRIMARY KEY,TYPE TEXT);
            INSERT INTO SG_CON_PWRGRID_P_NODE VALUES('n1','x'),('n2','x');
            ''')
        self.backend = DatabaseBackend(SQLiteDriver(self.db),source_id='fixture',schemas=['main'])
        self.rules = Path('config/business/model-selection.json').resolve()
        self.service = NetworkModels(self.backend, self.root/'models', self.rules, schema='main')
        def finish():
            self.service.close()
            self.service.executor.shutdown(wait=True)
        self.addCleanup(finish)

    def wait(self, ref):
        for _ in range(600):
            data = self.service.job(ref)
            if data['state'] in {'succeeded','failed'}: return data
            time.sleep(.05)
        self.fail('Build did not terminate')

    def inspect_ready(self, *args, **kwargs):
        job = self.wait(self.service.inspect(*args, **kwargs)['job_ref'])
        self.assertEqual(job['state'], 'succeeded', job)
        return job['inspection']

    def test_default_discovery_is_compact_and_never_checks_source_or_engines(self):
        from unittest.mock import patch
        with patch('data_gateway.network_models.version', side_effect=AssertionError('SDK probe during listing')), \
             patch('data_gateway.network_models.ModelSource', side_effect=AssertionError('Source access during listing')), \
             patch.object(self.service, '_demo_profile', side_effect=AssertionError('Demo details during listing')):
            data = self.service.discover()
        self.assertEqual(data['count'], 10)
        self.assertEqual([r['scope_id'] for r in data['scopes']],
                         ['state_grid','north','east','central','northeast','northwest','southwest','north_three','south_three','three_hua'])
        for row in data['scopes']:
            self.assertTrue({'scope_id','name','coverage','selection_profile','min_ac_kv','readiness'} <= set(row))
            self.assertEqual(row['readiness'], 'not_checked')
        self.assertEqual(data['scopes'][0]['min_ac_kv'], 500)
        self.assertEqual(data['scopes'][1]['min_ac_kv'], 330)
        self.assertEqual(data['source']['source_id'], 'fixture')
        self.assertEqual(data['source']['driver'], 'sqlite')
        self.assertIn('snapshot_id', data['source'])
        self.assertIn('source_snapshot', data['time_basis'])
        self.assertEqual(data['default_purpose'], 'topology')
        self.assertEqual(data['availability'], 'registered_scopes_not_readiness_verified')
        self.assertEqual(data['next_actions']['inspect']['tool'], 'inspect_network_model')
        self.assertLess(len(json.dumps(data, ensure_ascii=False).encode()), 9000)
        self.assertNotIn('scenario_schema', data)

    def test_detailed_discovery_remains_explicitly_available(self):
        from unittest.mock import patch
        with patch('data_gateway.network_models.version', return_value='fixture'):
            data = self.service.discover(detail=True)
        self.assertEqual(len(data['scopes']), 10)
        self.assertIn('scenario_schema', data)
        self.assertIn('selection_profiles', data)

    def test_isolators_and_available_parameter_tables_are_read(self):
        from data_gateway.network_model_source import ModelSource
        with sqlite3.connect(self.db) as c:
            c.executescript("""
            CREATE TABLE SG_DEV_DIS_B(ID TEXT PRIMARY KEY,NAME TEXT,ST_ID TEXT,VOLTAGE_TYPE INTEGER);
            INSERT INTO SG_DEV_DIS_B VALUES('dis','隔离','s1',1003);
            CREATE TABLE SG_DEV_GROUNDDIS_B(ID TEXT PRIMARY KEY,NAME TEXT,ST_ID TEXT,VOLTAGE_TYPE INTEGER);
            INSERT INTO SG_DEV_GROUNDDIS_B VALUES('ground','接地','s1',1003);
            INSERT INTO SG_CON_PWRGRID_R_TOPO VALUES('dis','n1','n2'),('ground','n1',NULL);
            CREATE TABLE SG_DEV_ACLINE_P(ID TEXT PRIMARY KEY,R TEXT,X TEXT,B TEXT);
            INSERT INTO SG_DEV_ACLINE_P VALUES('l','2','20','0.2');
            """)
        model=ModelSource(self.backend,self.rules,schema='main').extract('north')
        self.assertEqual(len(model['source_records']['equipment']['disconnectors']),1)
        self.assertEqual(len(model['source_records']['equipment']['ground_disconnectors']),1)
        self.assertEqual(model['lines'][0]['electrical_parameters']['R'],'2')
        self.assertFalse(model['quality']['power_flow_ready'])

    def test_inspection_keeps_missing_parameters_and_source_nodes(self):
        data = self.inspect_ready('north')
        self.assertEqual(data['counts']['lines'],1)
        self.assertEqual(data['counts']['nodes'],2)
        self.assertFalse(data['quality']['power_flow_ready'])
        self.assertIn('line_parameters_unverified',data['quality']['blocking_reasons'])

    def test_strict_computational_request_fails_without_artifact(self):
        data = self.wait(self.service.build('north',purpose='power_flow')['job_ref'])
        self.assertEqual(data['state'],'failed')
        self.assertEqual(data['error']['reason'],'model_not_calculation_ready')
        self.assertNotIn('artifact_ref',data)

    def test_both_formats_download_by_chunks_and_load(self):
        import pandapower as pp
        from data_gateway.model_engines import validate_native
        import zipfile
        for fmt in ['pandapower','pypsa']:
            first = self.service.build('north',target_format=fmt)
            self.assertEqual(first['job_ref'],self.service.build('华北',target_format=fmt)['job_ref'])
            job = self.wait(first['job_ref'])
            self.assertEqual(job['state'],'succeeded',job)
            manifest = self.service.artifact(job['artifact_ref'])
            content = bytearray(); offset = 0
            while True:
                chunk = self.service.read(job['artifact_ref'],offset,4096)
                content.extend(base64.b64decode(chunk['base64']))
                if chunk['next_offset'] is None: break
                offset = chunk['next_offset']
            self.assertEqual(hashlib.sha256(content).hexdigest(),manifest['sha256'])
            path = self.root/(fmt+'.zip');path.write_bytes(content)
            with zipfile.ZipFile(path) as z: z.extractall(self.root/fmt)
            model = self.root/fmt/manifest['model_file']
            net = pp.from_json(model) if fmt=='pandapower' else None
            validation=validate_native(model,fmt)
            self.assertEqual(len(net.bus) if fmt=='pandapower' else validation['buses'],2)
            self.assertEqual(len(net.line) if fmt=='pandapower' else validation['lines'],1)
            if fmt=='pandapower':
                self.assertTrue(net.line.r_ohm_per_km.isna().all())
                self.assertFalse(net.line.in_service.any())
            else:
                self.assertTrue(validation['unknown_r'])
                self.assertTrue(validation['inactive_lines'])
            self.assertFalse(manifest['quality']['power_flow_ready'])

    def test_native_equipment_structure_retains_unknown_parameters(self):
        import zipfile
        import pandapower as pp
        from data_gateway.model_engines import validate_native
        with sqlite3.connect(self.db) as c:
            c.executescript("""
            CREATE TABLE SG_DEV_PWRTRANSFM_B(ID TEXT PRIMARY KEY,NAME TEXT,ST_ID TEXT,VOLTAGE_TYPE INTEGER);
            INSERT INTO SG_DEV_PWRTRANSFM_B VALUES('t2','两绕组','s1',1003),('t3','三绕组','s1',1003);
            CREATE TABLE SG_DEV_TRANSFMWD_B(ID TEXT PRIMARY KEY,NAME TEXT,ST_ID TEXT,VOLTAGE_TYPE INTEGER,TRANSFM_ID TEXT);
            INSERT INTO SG_DEV_TRANSFMWD_B VALUES('w21','高','s1',1003,'t2'),('w22','低','s1',1005,'t2'),
              ('w31','高','s1',1003,'t3'),('w32','中','s1',1004,'t3'),('w33','低','s1',1005,'t3');
            CREATE TABLE SG_DEV_GENERATOR_B(ID TEXT PRIMARY KEY,NAME TEXT,ST_ID TEXT,VOLTAGE_TYPE INTEGER);
            INSERT INTO SG_DEV_GENERATOR_B VALUES('g','机组','s1',1003);
            CREATE TABLE SG_CON_LOAD_B(ID TEXT PRIMARY KEY,NAME TEXT,ST_ID TEXT,VOLTAGE_TYPE INTEGER);
            INSERT INTO SG_CON_LOAD_B VALUES('d','负荷','s1',1003);
            CREATE TABLE SG_DEV_BREAKER_B(ID TEXT PRIMARY KEY,NAME TEXT,ST_ID TEXT,VOLTAGE_TYPE INTEGER);
            INSERT INTO SG_DEV_BREAKER_B VALUES('sw','开关','s1',1003);
            INSERT INTO SG_CON_PWRGRID_P_NODE VALUES('n3','x'),('n4','x');
            INSERT INTO SG_CON_PWRGRID_R_TOPO VALUES('w21','n1',NULL),('w22','n3',NULL),
              ('w31','n1',NULL),('w32','n4',NULL),('w33','n3',NULL),
              ('g','n1',NULL),('d','n1',NULL),('sw','n1','n2');
            """)
        for fmt in ['pandapower','pypsa']:
            job=self.wait(self.service.build('north',target_format=fmt)['job_ref'])
            self.assertEqual(job['state'],'succeeded',job)
            meta=self.service.artifact(job['artifact_ref'])
            directory=self.root/fmt
            with zipfile.ZipFile(self.root/'models'/(job['artifact_ref']+'.zip')) as archive:archive.extractall(directory)
            net=pp.from_json(directory/meta['model_file']) if fmt=='pandapower' else None
            validation=validate_native(directory/meta['model_file'],fmt)
            if fmt=='pandapower':
                self.assertEqual(len(net.trafo),1);self.assertEqual(len(net.trafo3w),1)
                self.assertEqual(len(net.sgen),1);self.assertEqual(len(net.load),1);self.assertEqual(len(net.switch),1)
                self.assertTrue(net.trafo.vk_percent.isna().all());self.assertTrue(net.sgen.p_mw.isna().all())
                self.assertFalse(net.trafo.in_service.any());self.assertFalse(net.switch.closed.any())
            else:
                counts=validation['native_equipment_counts']
                self.assertEqual(counts['transformers2'],1);self.assertEqual(counts['generators'],1)
                self.assertEqual(counts['loads'],1);self.assertEqual(counts['switches'],1)
                self.assertTrue(validation['inactive_lines'])
                self.assertIn('three_winding_not_equivalenced',meta['native_equipment_omissions'])

    def test_input_and_path_guards(self):
        for arguments in [{'scope_id':'unknown'},{'scope_id':'north','model_time':'2026-01-01'},
                          {'scope_id':'north','boundary_policy':'invent_equivalent'},
                          {'scope_id':'north','target_format':'matpower'}]:
            with self.assertRaises(ValueError):self.service.build(**arguments)
        with self.assertRaises(ValueError): self.service.artifact('../../source.sqlite')
        with self.assertRaises(ValueError): self.service.read('a'*64,-1,4096)
        with self.assertRaises(ValueError): self.service.read('a'*64,0,9999999)

    def test_snapshot_change_invalidates_build_key(self):
        one = self.service.build('north',purpose='power_flow')['job_ref']
        self.wait(one)
        with sqlite3.connect(self.db) as c:c.execute("UPDATE SG_DEV_ACLINE_B SET NAME='变更'")
        two = self.service.build('north',purpose='power_flow')['job_ref']
        self.assertNotEqual(one,two)

    def test_missing_topology_reported_not_replaced_by_station_bus(self):
        with sqlite3.connect(self.db) as c:c.execute("DELETE FROM SG_CON_PWRGRID_R_TOPO WHERE ID='e1'")
        data = self.inspect_ready('north')
        self.assertEqual(data['counts']['exportable_lines'],0)
        self.assertIn('line_connection_incomplete',data['quality']['blocking_reasons'])

    def test_second_service_reuses_inflight_job_without_interrupting_owner(self):
        import threading
        entered,release=threading.Event(),threading.Event()
        original=self.service._extract
        def slow(arguments):
            entered.set()
            if not release.wait(5):raise RuntimeError('Test worker timed out')
            return original(arguments)
        self.service._extract=slow
        first=self.service.build('north',purpose='power_flow')
        self.assertTrue(entered.wait(2))
        other=NetworkModels(self.backend,self.root/'models',self.rules,schema='main')
        try:
            second=other.build('north',purpose='power_flow')
            self.assertEqual(first['job_ref'],second['job_ref'])
            self.assertNotEqual(second['state'],'failed')
            self.assertEqual(len(other.pending),0)
        finally:
            release.set();other.close()
        self.assertEqual(self.wait(first['job_ref'])['error']['reason'],'model_not_calculation_ready')

    def test_expired_artifact_cannot_be_read_or_returned_as_cache_hit(self):
        job=self.wait(self.service.build('north')['job_ref'])
        self.assertEqual(job['state'],'succeeded',job)
        ref=job['artifact_ref'];path=self.root/'models'/(ref+'.artifact.json')
        metadata=json.loads(path.read_text());metadata['expires_at']=0;path.write_text(json.dumps(metadata))
        with self.assertRaisesRegex(ValueError,'expired'):self.service.read(ref)
        new=self.service.build('north')
        self.assertFalse(new['cache_hit'])
        self.assertEqual(self.wait(new['job_ref'])['state'],'succeeded')

    def test_restart_cleans_only_abandoned_partial_artifacts(self):
        ref='a'*64;partial=self.root/'models'/(ref+'.building');partial.mkdir()
        (partial/'incomplete').write_bytes(b'partial data')
        path=self.root/'models'/(ref+'.job.json')
        path.write_text(json.dumps({'job_ref':ref,'state':'running','owner_pid':2147483647}))
        other=NetworkModels(self.backend,self.root/'models',self.rules,schema='main')
        try:
            self.assertEqual(other.job(ref)['error']['reason'],'model_build_interrupted')
            self.assertFalse(partial.exists())
        finally:other.close()

    def test_internal_only_boundary_is_explicit(self):
        with sqlite3.connect(self.db) as c:c.execute("UPDATE SG_CON_SUBSTATION_B SET PG_ID='outside' WHERE ID='s2'")
        retained=self.inspect_ready('north')
        internal=self.inspect_ready('north',boundary_policy='internal_only')
        self.assertEqual(retained['counts']['lines'],1)
        self.assertEqual(retained['counts']['boundary_lines'],1)
        self.assertEqual(internal['counts']['lines'],0)
        self.assertEqual(internal['quality']['excluded_by_reason']['explicit_internal_only_boundary'],1)


    def test_scenario_cache_identity_and_strict_positive_fixture(self):
        from data_gateway.network_model_source import EQUIPMENT
        with sqlite3.connect(self.db) as c:
            for table in EQUIPMENT.values():
                c.execute(f'CREATE TABLE {table}(ID TEXT PRIMARY KEY,ST_ID TEXT,VOLTAGE_TYPE INTEGER)')
            c.executescript('''CREATE TABLE SG_DEV_ACLINE_P(ID TEXT PRIMARY KEY,R REAL,X REAL,C_UF REAL,IMAXLONG REAL);
                INSERT INTO SG_DEV_ACLINE_P VALUES('l',2,20,0.2,1000);''')
        scenario={'name':'synthetic-complete-case','equipment':[{'id':'l','in_service':True}],
            'loads':[{'id':'d','node_id':'n2','p_mw':2,'q_mvar':.3}],
            'generators':[{'id':'g','node_id':'n1','control':'Slack','p_mw':0,'q_mvar':0,'vm_pu':1.01,
                'p_max_mw':20,'q_min_mvar':-10,'q_max_mvar':10,'cost':1}]}
        for fmt in ['pandapower','pypsa']:
            inspected=self.inspect_ready('north',purpose='power_flow',scenario=scenario,target_format=fmt)
            self.assertTrue(inspected['quality']['power_flow_ready'],inspected)
            first=self.wait(self.service.build('north',target_format=fmt,purpose='power_flow',scenario=scenario)['job_ref'])
            self.assertEqual(first['state'],'succeeded',first)
            meta=self.service.artifact(first['artifact_ref'])
            self.assertFalse(meta['quality']['demo_only'])
            self.assertIn('scenario-inputs.json',meta['files'])
            again=self.service.build('north',target_format=fmt,purpose='power_flow',scenario=scenario)
            self.assertTrue(again['cache_hit'])
            changed={**scenario,'name':'changed'}
            job=self.wait(self.service.build('north',target_format=fmt,purpose='power_flow',scenario=changed)['job_ref'])
            self.assertNotEqual(first['job_ref'],job['job_ref'])
            self.assertEqual(job['state'],'succeeded',job)


    def test_strict_cache_includes_numerical_profile(self):
        import shutil
        rules=self.root/'model-selection.json';profile=self.root/'model-demo.json'
        shutil.copyfile(self.rules,rules)
        shutil.copyfile(self.rules.with_name('model-demo.json'),profile)
        self.service.rules_path=rules
        first=self.wait(self.service.build('north',purpose='power_flow')['job_ref'])
        value=json.loads(profile.read_text());value['frequency_hz']=60
        profile.write_text(json.dumps(value))
        second=self.wait(self.service.build('north',purpose='power_flow')['job_ref'])
        self.assertNotEqual(first['job_ref'],second['job_ref'])


    def test_large_explicit_scope_reads_equipment_once_and_keeps_boundary(self):
        from unittest.mock import patch
        from data_gateway.network_model_source import ModelSource
        with sqlite3.connect(self.db) as c:
            c.executemany('INSERT INTO SG_CON_SUBSTATION_B VALUES(?,?,?)',
                          [(f'extra{i}', f'站{i}', '0101990101') for i in range(1000)])
            c.executescript("""
                CREATE TABLE SG_DEV_DIS_B(ID TEXT PRIMARY KEY,NAME TEXT,ST_ID TEXT,VOLTAGE_TYPE INTEGER);
                INSERT INTO SG_DEV_DIS_B VALUES('local','本地','s1',1005),('foreign','外部','outside',1005),('low','低压','s1',1010);
                INSERT INTO SG_DEV_ACLINE_B VALUES('boundary','跨界','s1','outside',1005,'1');
                INSERT INTO SG_CON_PWRGRID_R_TOPO VALUES('local','n1',NULL);
            """)
        source = ModelSource(self.backend, self.rules, schema='main')
        with patch.object(source, 'rows', wraps=source.rows) as reads:
            model = source.extract({'source_instance':'fixture','object_type':'grid','object_id':'0101990101'}, 'provincial')
        self.assertEqual([r['ID'] for r in model['source_records']['equipment']['disconnectors']], ['local'])
        self.assertIn('boundary', {r['ID'] for r in model['source_records']['lines']})
        equipment_reads = [call for call in reads.call_args_list if call.args[0]=='SG_DEV_DIS_B']
        self.assertEqual(len(equipment_reads), 1)
        self.assertEqual(equipment_reads[0].args[1], 'VOLTAGE_TYPE')


class ModelPublicationTest(unittest.TestCase):
    def test_model_tools_require_explicit_configuration(self):
        from data_gateway.service import Gateway
        from data_gateway.tool_profiles import publication
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup)
        root=Path(directory.name)
        with sqlite3.connect(root/'source.sqlite') as c:c.execute('CREATE TABLE EXAMPLE(ID TEXT PRIMARY KEY)')
        config={'data_backend':'database','database':{'driver':'sqlite','data_path':'source.sqlite','schemas':['main'],'source_id':'fixture'},
                'network_models':{'cache_path':'models','rules_path':str(Path('config/business/model-selection.json').resolve())}}
        from tests.binding_fixture import write_saved_binding
        write_saved_binding(root, config['database'])
        (root/'gateway.json').write_text(json.dumps(config))
        gateway=Gateway.from_file(root/'gateway.json')
        tools=set(publication(gateway)['published_tools'])
        self.assertIn('discover_network_models',tools)
        data=gateway.discover_network_models()
        self.assertEqual(data['status'],'ok')
        self.assertEqual(len(data['data']['scopes']),10)
        self.assertIn('read_network_model_artifact',tools)
        import asyncio
        from data_gateway.server import create_server
        from tests.binding_fixture import isolated_state
        with isolated_state(root):
            published = asyncio.run(create_server(gateway).list_tools())
        discovery = next(t for t in published if t.name == 'discover_network_models')
        self.assertFalse(discovery.inputSchema['properties']['detail']['default'])
        self.assertNotIn('detail', discovery.inputSchema.get('required', []))
        self.assertIn('仅问列表', discovery.description)
        detailed = gateway.discover_network_models(detail=True)
        self.assertIn('scenario_schema', detailed['data'])
        gateway.network_models.close()


