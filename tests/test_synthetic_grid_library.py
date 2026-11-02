import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.network_model_source import ModelSource
from data_gateway.network_model_parameters import convert_parameters
spec=importlib.util.spec_from_file_location('library',Path(__file__).resolve().parents[1]/'scripts/synthetic_grid_library.py');library=importlib.util.module_from_spec(spec);spec.loader.exec_module(library)

class GridLibraryTests(unittest.TestCase):
    def test_hierarchy_identity_counts_and_reproducibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'fixture';manifest=library.build(root,profile='quick');self.assertEqual(library.validate(root),manifest)
            catalog=json.loads((root/'catalog.json').read_text());entries=catalog['entries']
            self.assertEqual(len(entries),25)
            self.assertEqual([e['counts']['stations'] for e in entries if e['level']=='province'],[8,10,12,28,32,50])
            with sqlite3.connect(root/'data.sqlite') as db:
                self.assertEqual(db.execute('SELECT count(*) FROM SG_DEV_BUSBAR_B').fetchone()[0],manifest['counts']['stations']*6)
                self.assertEqual(db.execute('SELECT count(*) FROM SG_CON_SUBSTATION_B').fetchone()[0],manifest['counts']['stations'])
                self.assertEqual(db.execute('SELECT count(*) FROM SG_DEV_ACLINE_B').fetchone()[0],manifest['counts']['lines'])
                self.assertIsNone(db.execute("SELECT SYNCHRONOUS_AREA FROM SYN_GRID_IDENTITY WHERE ID='SYN-NATIONAL'").fetchone()[0])
                self.assertEqual(db.execute("SELECT COUNT(*) FROM SYN_GRID_SYNCHRONOUS_AREA WHERE GRID_ID='SYN-NATIONAL'").fetchone()[0],6)
                for i in range(6):
                    members=[f'SYN-PROVINCE-{i}',f'SYN-COMPANION-{i}-1',f'SYN-COMPANION-{i}-2']
                    for member in members:
                        self.assertEqual(db.execute('SELECT SYNCHRONOUS_AREA FROM SYN_GRID_IDENTITY WHERE ID=?',(member,)).fetchone()[0],f'SYN-REGION-{i}')
                        self.assertEqual(db.execute('SELECT AREA_ID FROM SYN_GRID_SYNCHRONOUS_AREA WHERE GRID_ID=?',(member,)).fetchall(),[(f'SYN-REGION-{i}',)])
            (root/'catalog.json').write_text('{}')
            with self.assertRaises(ValueError):library.validate(root)

    def test_real_extraction_case_references_and_parameters(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'fixture';library.build(root,profile='quick')
            backend=DatabaseBackend(SQLiteDriver(root/'data.sqlite'),source_id=library.SOURCE_ID,schemas=['main'])
            catalog=json.loads((root/'catalog.json').read_text())
            for entry in catalog['entries']:
                source=ModelSource(backend,root/'model-selection.json',schema='main').extract(entry['source_scope'],selection_profile='station',boundary_policy='internal_only')
                case=json.loads((root/entry['operating_case']).read_text())
                self.assertEqual(len(source['lines']),entry['counts']['lines'])
                self.assertEqual(source['counts']['boundary_lines'],0)
                if entry['level']=='province':self.assertEqual(source['counts']['excluded_boundary_lines'],2)
                self.assertEqual(source['counts']['busbars'],entry['counts']['busbar_devices'])
                self.assertEqual(convert_parameters(source,case)['issues'],[])
                slacks=sum(g['control']=='Slack' for g in case['generators'])
                self.assertEqual(slacks,6 if entry['level']=='national' else 1)
                for key in ['loads','generators','switches','equipment','transformers']:
                    self.assertEqual(len(case[key]),len({r['id'] for r in case[key]}))

    def test_formal_scale_contract_and_bounds(self):
        self.assertEqual(library.PROFILES['research'],[800,1000,1200,2800,3200,5000])
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):library.build(Path(tmp)/'invalid',profile='tiny')
            root=Path(tmp)/'link';root.symlink_to(Path(tmp),target_is_directory=True)
            with self.assertRaises(ValueError):library.build(root,profile='quick')
