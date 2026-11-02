import importlib.util
from pathlib import Path
import tempfile
import unittest
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.service import Gateway
from data_gateway.measurement import SourceError

spec = importlib.util.spec_from_file_location('build_database_fixture', Path(__file__).resolve().parents[1]/'scripts/build_database_fixture.py')
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)

class SyntheticDatabaseFixtureTests(unittest.TestCase):
    def test_business_statistics_and_pagination(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/'fixture'
            manifest = fixture.build(root)
            self.assertEqual(fixture.validate(root), manifest)
            gateway = Gateway.from_file(root/'gateway.json')
            start, end = manifest['window']
            for case in ['complete','missing']:
                ref = 'sim.0.'+case
                result = gateway.get_operation_statistics([dict(data_ref=ref,start_time=start,end_time=end)])['data'][0]['result']
                self.assertEqual(result['data']['count'], manifest['oracle'][ref]['count'])
                self.assertEqual(result['data']['mean'], manifest['oracle'][ref]['mean'])
            backend = DatabaseBackend(SQLiteDriver(root/'data.sqlite'), schemas=['main'])
            first = backend.query_records('OBJECTS',limit=2)
            self.assertEqual(first['next_offset'],2)
            self.assertEqual(len(backend.query_records('OBJECTS',limit=2,offset=2)['rows']),1)
            with backend.driver.session() as session:
                with self.assertRaises(Exception):
                    session.read('DELETE FROM OBJECTS',[],10)
            from data_gateway.database.series import read_series
            from data_gateway.contracts import DatabaseSeriesMapping
            mapping = DatabaseSeriesMapping(id='synthetic.power',table_pattern='main.H_{year}',value_columns=['V00','V01','V02','V03'],sample_seconds=900,bucket_seconds=3600)
            with self.assertRaises(SourceError):
                read_series(backend,mapping,'SYN000','P',start,end)

    def test_reproducibility_and_reject_tampered_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            a,b = Path(tmp)/'a',Path(tmp)/'b'
            self.assertEqual(fixture.build(a,seed=7),fixture.build(b,seed=7))
            (a/'gateway.json').write_text('{}')
            with self.assertRaises(ValueError): fixture.validate(a)
            with self.assertRaises(ValueError): fixture.build(b)
            with self.assertRaises(ValueError): fixture.build(Path(tmp)/'bad',days=91)

    def test_large_profile_validates_and_missing_annual_table_is_reported(self):
        from data_gateway.database.series import read_series
        from data_gateway.contracts import DatabaseSeriesMapping
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'large';manifest=fixture.build(root,profile='large')
            self.assertEqual(fixture.validate(root),manifest)
            backend=DatabaseBackend(SQLiteDriver(root/'data.sqlite'),schemas=['main'])
            mapping=DatabaseSeriesMapping(id='synthetic.power',table_pattern='main.H_{year}',value_columns=['V00','V01','V02','V03'],sample_seconds=900,bucket_seconds=3600)
            result=read_series(backend,mapping,'SYN000','P','2027-01-01T00:00:00+08:00','2027-01-01T01:00:00+08:00',discover_sources=True)
            self.assertEqual(result['missing_tables'],['main.H_2027'])
