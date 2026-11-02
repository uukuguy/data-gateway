import importlib.util
from pathlib import Path
import tempfile
import time
import unittest
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.network_models import NetworkModels
from data_gateway.network_model_source import ModelSource
spec=importlib.util.spec_from_file_location('model_fixture',Path(__file__).resolve().parents[1]/'scripts/build_model_fixture.py');fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)

class SyntheticModelTests(unittest.TestCase):
    def test_explicit_source_identity_can_inspect_and_build(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'fixture';manifest=fixture.build(root)
            backend=DatabaseBackend(SQLiteDriver(root/'data.sqlite'),source_id=manifest['source_scope']['source_instance'],schemas=['main'])
            service=NetworkModels(backend,root/'.cache/models',root/'model-selection.json',schema='main')
            try:
                scope='source-grid:'+manifest['source_scope']['object_id']
                case=json.loads((root/'operating-case.json').read_text())
                for operation in [service.inspect,service.build]:
                    job=operation(scope,purpose='power_flow',scenario=case,selection_profile='station',boundary_policy='internal_only')
                    for _ in range(3000):
                        job=service.job(job['job_ref'])
                        if job['state'] in {'succeeded','failed'}:break
                        time.sleep(.01)
                    self.assertEqual(job['state'],'succeeded',job)
                with self.assertRaises(ValueError):service._arguments('source-grid:')
            finally:service.close()

    def test_six_shapes_extract_and_validate(self):
        with tempfile.TemporaryDirectory() as tmp:
            for scenario in fixture.SCENARIOS:
                root=Path(tmp)/scenario;m=fixture.build(root,scenario=scenario)
                self.assertEqual(fixture.validate(root),m)
                backend=DatabaseBackend(SQLiteDriver(root/'data.sqlite'),source_id='synthetic:'+scenario,schemas=['main'])
                model=ModelSource(backend,root/'model-selection.json',schema='main').extract('north',selection_profile='station')
                self.assertEqual(len(model['lines']),m['oracle']['lines'])
                self.assertEqual(model['counts']['nodes'],m['oracle']['nodes'])
                self.assertFalse(model['quality']['power_flow_ready'])
                import json
                from data_gateway.network_model_parameters import convert_parameters
                scenario_input=json.loads((root/'operating-case.json').read_text())
                self.assertEqual(convert_parameters(model,scenario_input)['issues'],[])
                # Independently count connected components of the declared closed graph.
                parent={bus['id']:bus['id'] for bus in model['buses']}
                def find(node):
                    while parent[node]!=node: node=parent[node]
                    return node
                def join(a,b): parent[find(a)]=find(b)
                for line in model['lines']:join(line['from_node'],line['to_node'])
                for i in range(m['parameters']['stations']):
                    join(f'n{i}',f'lv{i}');join(f'n{i}',f'section{i}')
                self.assertEqual(len({find(node) for node in parent}),m['oracle']['connected_components'])


    def test_actual_model_inspection_and_topology_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'fixture';fixture.build(root)
            backend=DatabaseBackend(SQLiteDriver(root/'data.sqlite'),source_id='synthetic-model-v1:small_radial',schemas=['main'])
            service=NetworkModels(backend,root/'.cache/models',root/'model-selection.json',schema='main',cache_dataset_id='synthetic-model-v1:small_radial')
            try:
                ref=service.inspect('north')['job_ref']
                for _ in range(200):
                    job=service.job(ref)
                    if job['state'] in {'succeeded','failed'}:break
                    time.sleep(.01)
                self.assertEqual(job['state'],'succeeded',job)
                self.assertEqual(job['inspection']['counts']['lines'],3)
                self.assertFalse(job['inspection']['quality']['power_flow_ready'])
                page=service.view('north',level='region',limit=2)
                self.assertIsInstance(page,dict)
                manifest=fixture.validate(root)
                opened=service.open_view(None,scope=manifest['source_scope'],selection_profile='station')
                for _ in range(500):
                    if opened['state']!='preparing':break
                    time.sleep(.01)
                    opened=service.open_view(None,scope=manifest['source_scope'],selection_profile='station')
                self.assertEqual(opened['state'],'ready')
                self.assertEqual(opened['name'],'青岚电网')
                self.assertEqual(service.electrical.capabilities()['source_grid_models'][0]['name'],'青岚电网')

            finally:service.close()
            fixture.validate(root)

    def test_small_strict_operating_case_exports_and_solves(self):
        import importlib.util
        if importlib.util.find_spec('pandapower') is None:self.skipTest('pandapower SDK unavailable')
        import json
        import zipfile
        import pandapower as pp
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'fixture';fixture.build(root)
            backend=DatabaseBackend(SQLiteDriver(root/'data.sqlite'),source_id='synthetic-model-v1:small_radial',schemas=['main'])
            service=NetworkModels(backend,root/'.cache/models',root/'model-selection.json',schema='main',cache_dataset_id='synthetic-model-v1:small_radial')
            try:
                scenario=json.loads((root/'operating-case.json').read_text())
                ref=service.build('north',purpose='power_flow',scenario=scenario)['job_ref']
                for _ in range(3000):
                    job=service.job(ref)
                    if job['state'] in {'succeeded','failed'}:break
                    time.sleep(.01)
                self.assertEqual(job['state'],'succeeded',job)
                meta=service.artifact(job['artifact_ref'])
                with zipfile.ZipFile(root/'.cache/models'/(job['artifact_ref']+'.zip')) as archive:archive.extractall(Path(tmp)/'native')
                net=pp.from_json(Path(tmp)/'native'/meta['model_file'])
                pp.runpp(net,numba=False)
                self.assertTrue(net.converged)
                self.assertEqual(len(net.trafo),4)
                self.assertTrue(net.res_bus.vm_pu.between(.9,1.1).all())
            finally:service.close()

    def test_deliberately_missing_inputs_remain_distinct(self):
        with tempfile.TemporaryDirectory() as tmp:
            for case in ['missing_parameters','missing_topology']:
                root=Path(tmp)/case;fixture.build(root,case=case)
                backend=DatabaseBackend(SQLiteDriver(root/'data.sqlite'),source_id='synthetic:'+case,schemas=['main'])
                source=ModelSource(backend,root/'model-selection.json',schema='main').extract('north',selection_profile='station')
                if case=='missing_topology':
                    self.assertIn('line_connection_incomplete',source['quality']['blocking_reasons'])
                else:
                    import json
                    from data_gateway.network_model_parameters import convert_parameters
                    self.assertTrue(convert_parameters(source,json.loads((root/'operating-case.json').read_text()))['issues'])

    def test_pypsa_slack_initial_dispatch_is_finite_and_balances(self):
        import json
        import subprocess
        import zipfile
        from data_gateway.model_engines import interpreter
        if not Path(interpreter('pypsa')).is_file():self.skipTest('isolated PyPSA SDK unavailable')
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'fixture';fixture.build(root)
            service=NetworkModels(DatabaseBackend(SQLiteDriver(root/'data.sqlite'),source_id='synthetic-model-v1:small_radial',schemas=['main']),root/'.cache/models',root/'model-selection.json',schema='main')
            try:
                case=json.loads((root/'operating-case.json').read_text())
                ref=service.build('north',purpose='power_flow',target_format='pypsa',scenario=case)['job_ref']
                for _ in range(3000):
                    job=service.job(ref)
                    if job['state'] in {'succeeded','failed'}:break
                    time.sleep(.01)
                self.assertEqual(job['state'],'succeeded',job)
                meta=service.artifact(job['artifact_ref']);native=Path(tmp)/'native'
                with zipfile.ZipFile(root/'.cache/models'/(job['artifact_ref']+'.zip')) as archive:archive.extractall(native)
                code="""import pypsa,numpy as np,sys
n=pypsa.Network(sys.argv[1]);assert np.isfinite(n.generators.p_set).all();assert np.isfinite(n.generators.q_set).all()
assert n.pf()['converged'].to_numpy().all();assert np.isfinite(n.generators_t.p.to_numpy()).all()
loss=(n.lines_t.p0+n.lines_t.p1).sum().sum()+(n.transformers_t.p0+n.transformers_t.p1).sum().sum()
assert abs(n.generators_t.p.sum().sum()-n.loads_t.p.sum().sum()-loss)<.001
"""
                result=subprocess.run([interpreter('pypsa'),'-c',code,str(native/meta['model_file'])],capture_output=True,text=True,timeout=120)
                self.assertEqual(result.returncode,0,result.stderr)
            finally:service.close()
