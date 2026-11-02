"""Business fixtures must join to the model and obey independently checked balances."""
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from synthetic_business import append_business, analyze


class SyntheticBusinessTests(unittest.TestCase):
    def test_join_balance_storage_and_theme_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            entries = [dict(id='N', name='合成全国', level='national', parent_id=None),
                       dict(id='R', name='合成区域', level='region', parent_id='N')]
            with sqlite3.connect(root / 'data.sqlite') as db:
                db.executescript('''
                    CREATE TABLE SG_CON_PWRGRID_B(ID TEXT PRIMARY KEY,NAME TEXT,PARENT_ID TEXT);
                    CREATE TABLE SG_CON_SUBSTATION_B(ID TEXT PRIMARY KEY,NAME TEXT,PG_ID TEXT);
                    CREATE TABLE SG_DEV_GENERATOR_B(ID TEXT PRIMARY KEY,NAME TEXT,ST_ID TEXT);
                    CREATE TABLE SG_DEV_ACLINE_B(ID TEXT PRIMARY KEY,NAME TEXT,START_ST_ID TEXT,END_ST_ID TEXT);
                ''')
                for i in range(2):
                    gid = f'P{i}'
                    entries.append(dict(id=gid, name=f'测试省{i}', level='province', parent_id='R',
                                        counts={'stations':8}, representation='detailed'))
                    db.execute('INSERT INTO SG_CON_SUBSTATION_B VALUES(?,?,?)', (gid+':s0', '测试站', gid))
                    for j in range(4):
                        db.execute('INSERT INTO SG_DEV_GENERATOR_B VALUES(?,?,?)', (gid+':g'+str(j), '测试机组', gid+':s0'))
                    db.execute('INSERT INTO SG_DEV_ACLINE_B VALUES(?,?,?,?)', (gid+':l0', '测试线路', gid+':s0', gid+':s0'))
                db.executemany('INSERT INTO SG_CON_PWRGRID_B VALUES(?,?,?)', [(e['id'],e['name'],e['parent_id']) for e in entries])
            (root/'catalog.json').write_text(json.dumps({'entries':entries}))
            (root/'gateway.json').write_text(json.dumps({'datasets':[], 'database_series':[]}))
            manifest = append_business(root, days=2, variant_days=1)
            self.assertEqual(len(manifest['themes']), 7)
            with sqlite3.connect(root/'data.sqlite') as db:
                rows = db.execute('SELECT * FROM SYN_GRID_OPERATION_2026')
                names = [d[0] for d in rows.description]
                for raw in rows:
                    row=dict(zip(names,raw))
                    supply=row['THERMAL_MW']+row['RENEWABLE_MW']+row['NET_IMPORT_MW']+row['STORAGE_MW']
                    demand=row['LOAD_MW']-row['DR_MW']-row['UNSERVED_MW']+row['LOSS_MW']
                    self.assertAlmostEqual(supply,demand,places=6)
                    self.assertGreaterEqual(row['CURTAILMENT_MW'],0)
                    self.assertGreaterEqual(row['UNSERVED_MW'],0)
                self.assertEqual(db.execute('SELECT count(*) FROM SYN_STORAGE_TS_2026 WHERE SOC_MWH<0 OR SOC_MWH>CAPACITY_MWH').fetchone()[0],0)
                # National equals the region; provinces are not counted again.
                self.assertLess(db.execute('''SELECT max(abs(n.LOAD_MW-r.LOAD_MW)) FROM SYN_GRID_OPERATION_2026 n
                    JOIN SYN_GRID_OPERATION_2026 r ON n.SCENARIO_ID=r.SCENARIO_ID AND n.TIME=r.TIME
                    WHERE n.GRID_ID='N' AND r.GRID_ID='R' ''').fetchone()[0],1e-7)
            report=analyze(root)
            self.assertTrue(report['accounting_checks_passed'],report)
            self.assertEqual(report['comparison_window'],['2026-07-15 00:00:00','2026-07-16 00:00:00'])
            self.assertGreater(report['scenarios']['heatwave']['peak_load_mw'],report['scenarios']['baseline']['peak_load_mw'])
            self.assertGreater(report['scenarios']['outage']['unserved_mwh'],report['scenarios']['mitigated']['unserved_mwh'])
            self.assertGreater(report['scenarios']['renewable_surplus']['curtailment_mwh'],0)


if __name__ == '__main__':
    unittest.main()
