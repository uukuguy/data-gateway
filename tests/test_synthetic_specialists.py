import json
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from synthetic_grid_library import build,SOURCE_ID
from synthetic_specialists import append_specialists,validate_specialists
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.network_model_source import ModelSource
from data_gateway.network_models import NetworkModels

class SpecialistTests(unittest.TestCase):
    def test_eight_distinct_cases_prepare_strict_with_variants(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'fixture';build(root,profile='quick');entries=append_specialists(root)
            self.assertEqual(len(entries),8)
            self.assertEqual(validate_specialists(root)['origin'],'synthetic')
            backend=DatabaseBackend(SQLiteDriver(root/'data.sqlite'),source_id=SOURCE_ID,schemas=['main'])
            service=NetworkModels(backend,root/'.cache/models',root/'model-selection.json',schema='main')
            try:
                for entry in entries:
                    self.assertEqual(entry['family'],'specialist');self.assertEqual(entry['parent_id'],'SYN-SPECIALISTS')
                    source=ModelSource(backend,root/'model-selection.json',schema='main').extract(entry['source_scope'],selection_profile='station',boundary_policy='internal_only')
                    for key in ['generators','loads','transformers','breakers']:
                        self.assertEqual(source['counts'][key],entry['counts'][key],(entry['id'],key))
                    if entry['id'].endswith('renewable_storage'):self.assertEqual(entry['counts']['generators'],6)
                    for path in [entry['operating_case'],*entry['variants'].values()]:
                        import copy
                        case=json.loads((root/path).read_text());model=service._prepare(copy.deepcopy(source),{'scenario':case,'purpose':'power_flow'})
                        self.assertTrue(model['quality']['power_flow_ready'],(entry['id'],path,model['quality']))
                        self.assertFalse(model['quality']['demo_only'])
            finally:service.close()

    def test_soc_energy_equation_and_real_n1_branch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'fixture';build(root,profile='quick');entries=append_specialists(root)
            storage=next(e for e in entries if e['id'].endswith('renewable_storage'));schedule=json.loads((root/storage['soc_file']).read_text());energy=50
            for row in schedule['samples']:
                p=row['storage_power_mw'];energy+=(-p*.95 if p<0 else -p/.95)*.25
                self.assertAlmostEqual(energy,row['energy_mwh'],places=7);self.assertGreaterEqual(energy,0);self.assertLessEqual(energy,100)
            mesh=next(e for e in entries if e['id'].endswith('meshed'));base=json.loads((root/mesh['operating_case']).read_text());variant=json.loads((root/mesh['variants']['n_minus_one']).read_text())
            self.assertEqual(sum(r['in_service'] for r in base['equipment'])-sum(r['in_service'] for r in variant['equipment']),1)
            self.assertEqual([r['id'] for r in variant['equipment'] if not r['in_service']],[mesh['outaged_line']])

    def test_append_and_native_validator_reject_uncanonical_sources_before_access(self):
        from unittest.mock import patch
        import validate_synthetic_specialists as runner
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'fixture';build(root,profile='quick')
            original=(root/'gateway.json').read_bytes();(root/'gateway.json').write_text('{}')
            with patch('synthetic_specialists._append_specialists') as append:
                with self.assertRaises(ValueError):append_specialists(root)
                append.assert_not_called()
            (root/'gateway.json').write_bytes(original);append_specialists(root)
            # An origin label cannot authorize opening modified SQLite or rule files.
            for name in ['data.sqlite','gateway.json','model-selection.json']:
                original=(root/name).read_bytes();(root/name).write_text('forged synthetic content')
                with patch.object(runner,'SQLiteDriver') as driver:
                    with self.assertRaises(ValueError):runner.run(root)
                    driver.assert_not_called()
                (root/name).write_bytes(original)
            self.assertEqual(validate_specialists(root)['origin'],'synthetic')

    def test_specialist_synchronous_membership_is_explicit(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'fixture';build(root,profile='quick');append_specialists(root)
            with sqlite3.connect(root/'data.sqlite') as db:
                for key in ['islands','acdc']:
                    id='SYN-SPECIAL-'+key
                    self.assertIsNone(db.execute('SELECT SYNCHRONOUS_AREA FROM SYN_GRID_IDENTITY WHERE ID=?',(id,)).fetchone()[0])
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM SYN_GRID_SYNCHRONOUS_AREA WHERE GRID_ID=?',(id,)).fetchone()[0],2)

    def test_full_suite_bytes_are_reproducible_across_python_hash_seeds(self):
        import os
        import subprocess
        code = """import json,sys
from pathlib import Path
sys.path.insert(0,'scripts')
from build_synthetic_suite import build
from synthetic_grid_library import sha
root=Path(sys.argv[1]);build(root,profile='quick')
print(json.dumps({str(p.relative_to(root)):sha(p) for p in root.rglob('*') if p.is_file() and not p.name.endswith(('-wal','-shm'))},sort_keys=True))
"""
        with tempfile.TemporaryDirectory() as tmp:
            digests=[]
            # Seeds1/2 share this set order;4 exercises its reverse order.
            for hash_seed in ['1','2','4']:
                completed=subprocess.run([sys.executable,'-c',code,str(Path(tmp)/hash_seed)],cwd=Path(__file__).resolve().parents[1],env={**os.environ,'PYTHONHASHSEED':hash_seed},capture_output=True,text=True,timeout=120)
                self.assertEqual(completed.returncode,0,completed.stderr)
                digests.append(json.loads(completed.stdout))
            self.assertEqual(digests[0],digests[1]);self.assertEqual(digests[0],digests[2])
