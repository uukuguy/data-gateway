import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.contracts import DatabaseSeriesMapping
from data_gateway.object_metrics import ObjectMetrics
from data_gateway.source_errors import SourceError

class ObjectMetricTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);p=Path(tmp.name)/'db'
        with sqlite3.connect(p) as c:
            c.executescript('''
            CREATE TABLE SG_CON_PWRGRID_B(ID TEXT PRIMARY KEY,NAME TEXT);
            INSERT INTO SG_CON_PWRGRID_B VALUES('01','测试电网');
            CREATE TABLE SG_SYS_MEAS_B(OBJ_ID TEXT,MEAS_ID TEXT,TABLE_NAME_ENG TEXT,MEAS_TYPE INTEGER,NAME_CHN TEXT,DESCR TEXT,PRIMARY KEY(OBJ_ID,MEAS_ID));
            INSERT INTO SG_SYS_MEAS_B VALUES('0101','P','SG_CON_PWRGRID_B',2001,'发电有功','发电有功'),('0101','OLD','SG_CON_PWRGRID_B',2001,'旧指标（作废）','已作废');
            CREATE TABLE SG_DIC_MEASTYPE(CODE INTEGER PRIMARY KEY,DIMENSION TEXT);
            INSERT INTO SG_DIC_MEASTYPE VALUES(2001,'MW');
            ''')
        b=DatabaseBackend(SQLiteDriver(p),source_id='fixture',schemas=['main'])
        mapping=DatabaseSeriesMapping(id='grid',object_table='main.SG_CON_PWRGRID_B',object_type='0101',table_pattern='main.H_{year}',value_column='V',sample_seconds=60,bucket_seconds=60)
        self.calls=[]
        self.gateway=SimpleNamespace(metadata_database=b,database=b,catalog=SimpleNamespace(settings=SimpleNamespace(database_series=[mapping])),query_database_series=lambda **kw:self.calls.append(kw) or {'status':'ok'})
        self.service=ObjectMetrics(self.gateway,schema='main')
        self.ref={'source_instance':'fixture','object_type':'grid','object_id':'01'}

    def test_missing_metric_key_column_rejects_page(self):
        with sqlite3.connect(self.gateway.database.driver.data_path) as db:
            db.execute("ALTER TABLE SG_SYS_MEAS_B RENAME COLUMN MEAS_ID TO OTHER")
        with self.assertRaises(SourceError) as failure:
            self.service.list(self.ref)
        self.assertEqual(failure.exception.reason, "metric_schema_not_supported")

    def test_blank_metric_identity_rejects_page(self):
        with sqlite3.connect(self.gateway.database.driver.data_path) as db:
            db.execute("UPDATE SG_SYS_MEAS_B SET MEAS_ID=' ' WHERE MEAS_ID='P'")
        with self.assertRaises(SourceError) as failure:
            self.service.list(self.ref)
        self.assertEqual(failure.exception.reason, "metric_identity_invalid")

    def test_missing_optional_unit_metadata_preserves_definitions(self):
        with sqlite3.connect(self.gateway.database.driver.data_path) as db:
            db.execute("ALTER TABLE SG_SYS_MEAS_B DROP COLUMN MEAS_TYPE")
        metrics = self.service.list(self.ref)["metrics"]
        self.assertTrue(metrics)
        for metric in metrics:
            self.assertIsNone(metric["unit"])
            self.assertIn("unit_not_confirmed", metric["gaps"])

    def test_incomplete_unit_dictionary_preserves_definitions(self):
        with sqlite3.connect(self.gateway.database.driver.data_path) as db:
            db.execute("ALTER TABLE SG_DIC_MEASTYPE RENAME COLUMN DIMENSION TO OTHER")
        metrics = self.service.list(self.ref)["metrics"]
        self.assertTrue(metrics)
        self.assertTrue(all("unit_not_confirmed" in m["gaps"] for m in metrics))

    def test_coerced_metric_filter_is_not_an_exact_match(self):
        with sqlite3.connect(self.gateway.database.driver.data_path) as db:
            db.executescript("""
                ALTER TABLE SG_SYS_MEAS_B RENAME TO OLD_DEFS;
                CREATE TABLE SG_SYS_MEAS_B(OBJ_ID TEXT, MEAS_ID TEXT COLLATE NOCASE,
                                           TABLE_NAME_ENG TEXT, MEAS_TYPE TEXT);
                INSERT INTO SG_SYS_MEAS_B SELECT OBJ_ID,MEAS_ID,TABLE_NAME_ENG,MEAS_TYPE FROM OLD_DEFS;
            """)
        with self.assertRaises(SourceError) as failure:
            self.service.list(self.ref, measurement_id="p")
        self.assertEqual(failure.exception.reason, "metric_identity_mismatch")

    def test_unit_dictionary_requires_exact_code(self):
        with sqlite3.connect(self.gateway.database.driver.data_path) as db:
            db.executescript("""
                DROP TABLE SG_DIC_MEASTYPE;
                CREATE TABLE SG_DIC_MEASTYPE(CODE TEXT COLLATE NOCASE, DIMENSION TEXT);
                INSERT INTO SG_DIC_MEASTYPE VALUES ('X','wrong');
                UPDATE SG_SYS_MEAS_B SET MEAS_TYPE='x';
            """)
        metrics = self.service.list(self.ref)["metrics"]
        self.assertTrue(metrics)
        self.assertTrue(all(m["unit"] is None for m in metrics))

    def test_generator_requires_active_identity_and_matching_table(self):
        path = self.gateway.database.driver.data_path
        with sqlite3.connect(path) as db:
            db.executescript("""
                CREATE TABLE SG_DEV_GENERATOR_B(ID TEXT PRIMARY KEY, NAME TEXT, ST_ID TEXT);
                INSERT INTO SG_DEV_GENERATOR_B VALUES('g','generator',NULL);
                CREATE TABLE SG_META_OBJECT(CODE TEXT, NAME_ENG TEXT, EFFECT_FLAG TEXT);
                INSERT INTO SG_META_OBJECT VALUES('1101','GENERATOR','Y');
                INSERT INTO SG_SYS_MEAS_B(OBJ_ID, MEAS_ID, TABLE_NAME_ENG, MEAS_TYPE) VALUES
                    ('0101','foreign','SG_DEV_GENERATOR_B',2001),
                    ('1101','wrong','SG_CON_PWRGRID_B',2001),
                    ('1101','power','SG_DEV_GENERATOR_B',2001);
            """)
        ref = dict(self.ref, object_type='generator', object_id='g')
        def lookup(**kwargs):
            return self.service.list(ref, **kwargs)
        page = lookup(limit=1)
        self.assertEqual([m['measurement_id'] for m in page['metrics']], ['power'])
        self.assertIsNone(page['next_offset'])
        self.assertEqual(lookup(measurement_id='foreign')['metrics'], [])
        with sqlite3.connect(path) as db:
            db.execute("UPDATE SG_META_OBJECT SET EFFECT_FLAG='N'")
        with self.assertRaises(SourceError) as exc:
            self.service.list(ref)
        self.assertEqual(exc.exception.reason, 'metric_object_binding_unverified')

    def test_units_routes_and_obsolete_definitions(self):
        metrics=self.service.list(self.ref)['metrics'];by={m['measurement_id']:m for m in metrics}
        self.assertEqual(by['P']['unit'],'MW');self.assertEqual(len(by['P']['query_options']),1)
        self.assertEqual(by['OLD']['query_options'],[])
        self.assertFalse(by['P']['window_data_verified'])

    def test_discovery_batches_units_and_preserves_ambiguity(self):
        from contextlib import contextmanager
        with sqlite3.connect(self.gateway.database.driver.data_path) as db:
            db.execute("INSERT INTO SG_SYS_MEAS_B VALUES ('0101','P2','SG_CON_PWRGRID_B',2002,'其他','其他')")
            db.execute("INSERT INTO SG_DIC_MEASTYPE VALUES (2002,'kV')")
        calls = []
        original = self.gateway.database.driver.session
        @contextmanager
        def trace(*args, **kwargs):
            with original(*args, **kwargs) as session:
                read = session.read
                def record(sql, parameters=(), max_rows=1000):
                    if 'SG_DIC_MEASTYPE' in sql:
                        calls.append((sql, parameters))
                    return read(sql, parameters, max_rows)
                session.read = record
                yield session
        self.gateway.database.driver.session = trace
        rows = self.service.list(self.ref)['metrics']
        self.assertEqual({r['measurement_id']: r['unit'] for r in rows}['P2'], 'kV')
        self.assertEqual(len(calls), 1)
        self.assertEqual(set(calls[0][1]), {'2001', '2002'})

    def test_metric_search_by_business_label_and_exact_code(self):
        found=self.service.list(self.ref,query='发电')
        self.assertEqual([m['measurement_id'] for m in found['metrics']],['P'])
        self.assertEqual(self.service.list(self.ref,measurement_id='P',query='旧')['metrics'],[])
        self.assertEqual(self.service.list(self.ref,query="' OR 1=1 --")['metrics'],[])

    def test_query_uses_discovered_identity_not_table_arguments(self):
        ref=next(m for m in self.service.list(self.ref)['metrics'] if m['measurement_id']=='P')['query_options'][0]['metric_ref']
        self.service.query(ref,'2025-01-01T00:00:00+08:00','2025-01-01T00:01:00+08:00')
        self.assertEqual(self.calls[0]['object_id'],'01');self.assertEqual(self.calls[0]['measurement_id'],'P')

    def test_changed_mapping_and_foreign_object_rejected(self):
        ref=next(m for m in self.service.list(self.ref)['metrics'] if m['measurement_id']=='P')['query_options'][0]['metric_ref']
        self.gateway.catalog.settings.database_series=[]
        for operation in (
            lambda: self.service.query(ref, 'x', 'y'),
            lambda: self.service.sources(ref, 'x', 'y'),
            lambda: self.service.availability(ref, 2025, 2025),
        ):
            with self.assertRaises(SourceError) as failure:
                operation()
            self.assertEqual(failure.exception.reason, 'metric_revision_changed')
            self.assertIn('list_object_metrics', str(failure.exception))
        self.assertEqual(self.calls, [])
        with self.assertRaises(ValueError):
            self.service.sources({'revision': 'missing_fields'}, 'x', 'y')
        with self.assertRaises(ValueError):self.service.list({**self.ref,'source_instance':'other'})

    def test_discovery_exposes_partition_years_without_claiming_object_records(self):
        with sqlite3.connect(self.gateway.database.driver.data_path) as c:
            c.execute('CREATE TABLE H_2025(ID TEXT PRIMARY KEY)')
        page=self.service.list(self.ref)
        summary=page['partition_summary']
        self.assertEqual(summary['mappings']['grid']['available_partition_years'],[2025])
        self.assertFalse(summary['object_records_verified'])
        option=next(m for m in page['metrics'] if m['measurement_id']=='P')['query_options'][0]
        self.assertEqual(option['available_partition_years'],[2025])
        self.assertFalse(option['object_records_verified'])

    def test_storage_metric_identity_does_not_require_redundant_table_name(self):
        with sqlite3.connect(self.gateway.database.driver.data_path) as c:
            c.executescript('''
            CREATE TABLE SG_CON_ESUNIT_B(ID TEXT PRIMARY KEY,NAME TEXT);
            INSERT INTO SG_CON_ESUNIT_B VALUES('e','储能单元');
            CREATE TABLE SG_META_OBJECT(CODE TEXT PRIMARY KEY,NAME_ENG TEXT,EFFECT_FLAG TEXT);
            INSERT INTO SG_META_OBJECT VALUES('0160','ESUNIT','Y');
            INSERT INTO SG_SYS_MEAS_B VALUES('0160','SOC',NULL,2001,'荷电状态','测试');
            ''')
        mapping=self.gateway.catalog.settings.database_series[0].model_copy(update={
            'id':'storage','object_table':'main.SG_CON_ESUNIT_B','object_type':'0160'})
        self.gateway.catalog.settings.database_series=[mapping]
        metrics=self.service.list({'source_instance':'fixture','object_type':'storage_unit','object_id':'e'})['metrics']
        self.assertEqual(metrics[0]['measurement_id'],'SOC')
        self.assertEqual(metrics[0]['query_options'][0]['metric_ref']['measurement_object_type'],'0160')
        response=self.service.query(metrics[0]['query_options'][0]['metric_ref'],'2024-03-04T09:00:00+08:00','2024-03-04T09:01:00+08:00')
        self.assertEqual(response['status'],'partial')
        self.assertIn('storage_measurement_scale_unverified',[g['reason'] for g in response['gaps']])
        with sqlite3.connect(self.gateway.database.driver.data_path) as c:
            c.execute("UPDATE SG_META_OBJECT SET NAME_ENG='OTHER'")
        from data_gateway.measurement import SourceError
        with self.assertRaises(SourceError):self.service.list({'source_instance':'fixture','object_type':'storage_unit','object_id':'e'})

    def test_snapshot_change_invalidates_reference_and_coverage(self):
        from copy import copy
        from data_gateway.coverage_index import source_revision

        self.gateway.database = copy(self.gateway.metadata_database)
        for backend in (self.gateway.database, self.gateway.metadata_database):
            with self.subTest(data=backend is self.gateway.database):
                ref = self.service.list(self.ref, measurement_id='P')['metrics'][0]['query_options'][0]['metric_ref']
                before = source_revision(self.gateway)
                backend.snapshot_id = 'next'
                with self.assertRaises(SourceError) as failure:
                    self.service.query(ref, 'x', 'y')
                self.assertEqual(failure.exception.reason, 'metric_revision_changed')
                self.assertNotEqual(before, source_revision(self.gateway))
        self.assertEqual(self.calls, [])

    def test_definition_page_rejects_change_during_or_between_reads(self):
        from unittest.mock import patch

        first = self.service.list(self.ref, limit=1)
        args = dict(limit=1, offset=first['next_offset'],
                    expected_definition_revision=first['definition_revision'])
        self.assertEqual(self.service.list(self.ref, **args)['definition_revision'],
                         first['definition_revision'])
        backend = self.gateway.metadata_database
        original = backend.query_records

        def read(table, **kwargs):
            page = original(table, **kwargs)
            if table.endswith('.SG_SYS_MEAS_B'):
                with sqlite3.connect(backend.driver.data_path) as db:
                    db.execute("UPDATE SG_DIC_MEASTYPE SET DIMENSION='kW'")
            return page

        with patch.object(backend, 'query_records', read):
            with self.assertRaises(SourceError) as error:
                self.service.list(self.ref)
            self.assertEqual(error.exception.reason, 'source_changed')
        with self.assertRaises(SourceError) as error:
            self.service.list(self.ref, **args)
        self.assertEqual(error.exception.reason, 'metric_revision_changed')
        fresh = self.service.list(self.ref)
        self.assertNotEqual(fresh['definition_revision'], first['definition_revision'])
        self.assertEqual({m['unit'] for m in fresh['metrics']}, {'kW'})
