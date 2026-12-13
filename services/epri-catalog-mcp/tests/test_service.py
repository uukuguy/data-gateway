import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import unittest

class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        path=Path(self.tmp.name)/'data.sqlite'
        with sqlite3.connect(path) as db:
            db.executescript('CREATE TABLE SG_CON_PWRGRID_B(ID TEXT PRIMARY KEY, NAME TEXT, PARENT_ID TEXT, PHONE TEXT); CREATE TABLE SG_CON_SUBSTATION_B(ID TEXT PRIMARY KEY,NAME TEXT,PG_ID TEXT); CREATE TABLE SG_SYS_MEAS_B(MEAS_ID TEXT,OBJ_ID TEXT,TABLE_NAME_ENG TEXT,NAME_CHN TEXT,DESCR TEXT,MEAS_TYPE TEXT); CREATE TABLE SG_DIC_MEASTYPE(CODE TEXT,DIMENSION TEXT);')
            db.executemany('INSERT INTO SG_CON_PWRGRID_B VALUES(?,?,?,?)',[('0101990100','国家电网',None,'secret'),('0101990101','华北电网','0101990100','secret'),('g2','child','0101990101','secret')])
            db.execute("INSERT INTO SG_CON_SUBSTATION_B VALUES('s1','station','g2')")
            db.execute("INSERT INTO SG_SYS_MEAS_B VALUES('m1','obj','SG_CON_PWRGRID_B','发电有功','definition','p')")
            db.execute("INSERT INTO SG_DIC_MEASTYPE VALUES('p','MW')")
        self.assertIsNotNone(importlib.util.find_spec('epri_catalog'),'Independent catalog package must exist')
        from epri_catalog.service import CatalogService
        self.service=CatalogService({'driver':'sqlite','data_path':str(path),'source_id':'synthetic','schemas':['main'],'catalog_schema':'main','allowed_tables':['main.*']})
        self.ref={'source_instance':'synthetic','object_type':'grid','object_id':'0101990101'}

    def test_environment_guard_runs_before_any_database_access(self):
        from unittest.mock import patch
        driver = self.service.backend.driver
        with patch.object(driver, 'session') as opened, patch.object(driver, 'cache_identity') as observed:
            for name in self.service.tools:
                if name == 'describe_service':
                    continue
                with self.subTest(tool=name):
                    result = getattr(self.service, name)(expected_data_environment='live_production')
                    self.assertEqual(result['status'], 'error')
                    self.assertEqual(result['data'], {})
                    self.assertEqual(result['error']['reason'], 'data_environment_unknown')
                    self.assertIs(result['error']['scope']['executed'], False)
                    self.assertIs(result['error']['scope']['source_accessed'], False)
            opened.assert_not_called()
            observed.assert_not_called()

    def test_identity_guard_precedes_driver_and_metadata_access(self):
        from unittest.mock import patch
        from hashlib import sha256
        import json
        service = type(self.service)({**self.service.settings.model_dump(), 'data_environment':'synthetic'})
        description = service.describe_service()['data']
        guards = {'expected_data_environment': 'synthetic'}
        for field in ('source', 'service'):
            value = description[field + '_instance']
            guards['expected_' + field + '_sha256'] = sha256(json.dumps(value).encode()).hexdigest()
        self.assertEqual(description['read_constraints'], guards)
        driver = service.backend.driver
        with patch.object(driver, 'session') as opened, patch.object(driver, 'cache_identity') as observed:
            for name in service.tools:
                if name == 'describe_service':
                    continue
                for field in ('source', 'service'):
                    with self.subTest(tool=name, field=field):
                        args = {**guards, 'expected_' + field + '_sha256': '0' * 64}
                        result = getattr(service, name)(**args)
                        self.assertEqual(result['data'], {})
                        self.assertEqual(result['error']['reason'], field + '_instance_mismatch')
                        self.assertIs(result['error']['scope']['executed'], False)
                        self.assertIs(result['error']['scope']['source_accessed'], False)
            opened.assert_not_called()
            observed.assert_not_called()
        self.assertEqual(service.search_data_catalog(**guards)['status'], 'ok')

    def test_environment_guard_matching_and_mismatched_copy(self):
        service = type(self.service)({**self.service.settings.model_dump(), 'data_environment':'historical_copy'})
        result = service.search_data_catalog(expected_data_environment='live_production')
        self.assertEqual(result['error']['reason'], 'data_environment_mismatch')
        self.assertEqual(result['provenance']['data_environment'], 'historical_copy')
        self.assertEqual(result['data'], {})
        matched = service.search_data_catalog(expected_data_environment='historical_copy')
        self.assertEqual(matched['status'], 'ok')
        self.assertEqual(matched['data'], service.search_data_catalog()['data'])

    def test_source_environment_requires_explicit_configuration(self):
        from epri_catalog.service import CatalogService
        config = self.service.settings.model_dump()
        # Neither the source ID nor the database driver establishes environment.
        unknown = self.service.describe_service()
        self.assertIsNone(unknown['data']['read_constraints'])
        self.assertEqual(unknown['data']['environment_basis'], 'not_declared')
        self.assertEqual(unknown['provenance']['data_environment'], 'unknown')
        with self.assertRaises(ValueError):
            CatalogService({**config, 'data_environment': 'prod'})
        for label in ('historical_copy', 'synthetic', 'live_production'):
            service = CatalogService({**config, 'data_environment': label})
            result = service.describe_service()
            constraints = result['data']['read_constraints']
            self.assertEqual(constraints['expected_data_environment'], label)
            self.assertEqual(service.search_data_catalog(**constraints)['status'], 'ok')
            self.assertEqual(result['data']['data_environment'], label)
            self.assertEqual(result['data']['environment_basis'], 'service_configuration')
            self.assertIs(result['data']['coverage_verified'], False)
            self.assertIs(result['data']['freshness_verified'], False)
            for response in (result, service.search_data_catalog(), service.describe_data_table('main.forbidden')):
                self.assertEqual(response['provenance']['data_environment'], label)

    def test_objects_and_sensitive_fields(self):
        result=self.service.find_business_objects('grid',limit=1)
        self.assertEqual(result['status'],'ok',result)
        self.assertIsNotNone(result['data']['next_offset'])
        detail=self.service.get_business_object(self.ref)
        self.assertEqual(detail['status'],'ok',detail)
        self.assertNotIn('PHONE',str(detail))
        self.assertNotIn('secret',str(detail))
        self.assertEqual(detail['data']['relations'][0]['status'],'resolved')

    def test_missing_metric_key_column_rejects_page(self):
        with sqlite3.connect(Path(self.tmp.name) / "data.sqlite") as db:
            db.execute("ALTER TABLE SG_SYS_MEAS_B RENAME COLUMN MEAS_ID TO OTHER")
        result = self.service.list_object_metrics(self.ref)
        self.assertEqual(result["error"]["reason"], "metric_schema_not_supported")
        self.assertEqual(result["data"], {})

    def test_blank_metric_identity_rejects_page(self):
        with sqlite3.connect(Path(self.tmp.name) / "data.sqlite") as db:
            db.execute("UPDATE SG_SYS_MEAS_B SET MEAS_ID=' ' WHERE MEAS_ID='m1'")
        result = self.service.list_object_metrics(self.ref)
        self.assertEqual(result["error"]["reason"], "metric_identity_invalid")
        self.assertEqual(result["data"], {})

    def test_missing_optional_unit_metadata_preserves_definitions(self):
        with sqlite3.connect(Path(self.tmp.name) / "data.sqlite") as db:
            db.execute("ALTER TABLE SG_SYS_MEAS_B DROP COLUMN MEAS_TYPE")
        metrics = self.service.list_object_metrics(self.ref)["data"]["metrics"]
        self.assertTrue(metrics)
        for metric in metrics:
            self.assertIsNone(metric["unit"])
            self.assertIn("unit_not_confirmed", metric["gaps"])

    def test_incomplete_unit_dictionary_preserves_definitions(self):
        with sqlite3.connect(Path(self.tmp.name) / "data.sqlite") as db:
            db.execute("ALTER TABLE SG_DIC_MEASTYPE RENAME COLUMN DIMENSION TO OTHER")
        metrics = self.service.list_object_metrics(self.ref)["data"]["metrics"]
        self.assertTrue(metrics)
        self.assertTrue(all("unit_not_confirmed" in m["gaps"] for m in metrics))

    def test_coerced_metric_filter_is_not_an_exact_match(self):
        with sqlite3.connect(Path(self.tmp.name) / "data.sqlite") as db:
            db.executescript("""
                ALTER TABLE SG_SYS_MEAS_B RENAME TO OLD_DEFS;
                CREATE TABLE SG_SYS_MEAS_B(OBJ_ID TEXT, MEAS_ID TEXT COLLATE NOCASE,
                                           TABLE_NAME_ENG TEXT, MEAS_TYPE TEXT);
                INSERT INTO SG_SYS_MEAS_B SELECT OBJ_ID,MEAS_ID,TABLE_NAME_ENG,MEAS_TYPE FROM OLD_DEFS;
            """)
        result = self.service.list_object_metrics(self.ref, measurement_id="M1")
        self.assertEqual(result["error"]["reason"], "metric_identity_mismatch")
        self.assertEqual(result["data"], {})

    def test_unit_dictionary_requires_exact_code(self):
        with sqlite3.connect(Path(self.tmp.name) / "data.sqlite") as db:
            db.executescript("""
                DROP TABLE SG_DIC_MEASTYPE;
                CREATE TABLE SG_DIC_MEASTYPE(CODE TEXT COLLATE NOCASE, DIMENSION TEXT);
                INSERT INTO SG_DIC_MEASTYPE VALUES ('X','wrong');
                UPDATE SG_SYS_MEAS_B SET MEAS_TYPE='x';
            """)
        metrics = self.service.list_object_metrics(self.ref)["data"]["metrics"]
        self.assertTrue(metrics)
        self.assertTrue(all(m["unit"] is None for m in metrics))

    def test_generator_requires_active_identity_and_matching_table(self):
        path = Path(self.tmp.name)/'data.sqlite'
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
            result = self.service.list_object_metrics(ref, **kwargs)
            self.assertEqual(result['status'], 'ok', result)
            return result['data']
        page = lookup(limit=1)
        self.assertEqual([m['measurement_id'] for m in page['metrics']], ['power'])
        self.assertIsNone(page['next_offset'])
        self.assertEqual(lookup(measurement_id='foreign')['metrics'], [])
        with sqlite3.connect(path) as db:
            db.execute("UPDATE SG_META_OBJECT SET EFFECT_FLAG='N'")
        result = self.service.list_object_metrics(ref)
        self.assertEqual(result['error']['reason'], 'metric_object_binding_unverified')

    def test_metrics(self):
        result=self.service.list_object_metrics(self.ref)
        self.assertEqual(result['status'],'ok',result)
        self.assertEqual(result['data']['metrics'][0]['unit'],'MW')
        self.assertFalse(result['data']['metrics'][0]['window_data_verified'])

    def test_continuation_bound_to_environment_and_service(self):
        from epri_catalog.service import CatalogService
        config = self.service.settings.model_dump()
        first = self.service.get_region_members('north', limit=1)['data']
        continuation = dict(limit=1, offset=1, expected_scope_ref=first['scope_ref'])
        self.assertEqual(CatalogService(config).get_region_members('north', **continuation)['status'], 'ok')
        for change in ({'data_environment': 'live_production'}, {'instance_id': 'other'}):
            other = CatalogService({**config, **change})
            rejected = other.get_region_members('north', **continuation)
            self.assertEqual(rejected['status'], 'error')
            self.assertEqual(rejected['error']['reason'], 'region_scope_changed')
            self.assertEqual(rejected['data'], {})
            current = other.get_region_members('north', limit=1)['data']
            self.assertNotEqual(first['scope_ref'], current['scope_ref'])
            self.assertEqual(first['source_revision'], current['source_revision'])
            self.assertEqual(other.get_region_members('north', offset=1, expected_scope_ref=current['scope_ref'])['status'], 'ok')

    def test_regions(self):
        result=self.service.get_region_members('north',limit=1)
        self.assertEqual(result['status'],'ok',result)
        self.assertEqual(result['data']['total_members'],2)
        self.assertEqual(result['data']['next_offset'],1)
        self.assertEqual(self.service.get_region_members('north',expected_scope_ref='changed')['status'],'error')

    def test_region_scan_uses_one_read_session_across_batches(self):
        from unittest.mock import patch
        backend = self.service.backend
        backend.max_rows = 1
        self.assertEqual(self.service.get_region_members('north')['status'], 'ok')
        with patch.object(backend.driver,'session',wraps=backend.driver.session) as opened:
            first = self.service.get_region_members('north',limit=1)
            self.assertEqual(first['status'],'ok')
            self.assertEqual(opened.call_count,1)
        revision = first['data']['scope_ref']
        second = self.service.get_region_members('north',limit=1,offset=1,expected_scope_ref=revision)
        self.assertEqual(second['data']['members'][0]['object_ref']['object_id'],'g2')
        self.assertNotIn('secret',str(second))

    def test_region_scan_limits_and_source_change(self):
        from unittest.mock import patch
        backend = self.service.backend
        self.service.regions.max_catalog_rows = 2
        over = self.service.get_region_members('north')
        self.assertEqual(over['error']['reason'],'region_catalog_limit')
        self.service.regions.max_catalog_rows = 3
        self.assertEqual(self.service.get_region_members('north')['status'],'ok')
        with patch.object(backend,'describe_table',return_value={'primary_key':[],'columns':[]}):
            self.assertEqual(self.service.get_region_members('north')['error']['reason'],'region_order_unverified')
        with patch.object(backend.driver,'cache_identity',side_effect=['old']+['new']*30):
            self.assertEqual(self.service.get_region_members('north')['error']['reason'],'region_source_changed')

    def test_source_mismatch_and_no_query_tool(self):
        self.assertEqual(self.service.get_business_object({**self.ref,'source_instance':'production'})['status'],'error')
        self.assertFalse(hasattr(self.service,'execute_data_query'))
        self.assertFalse(hasattr(self.service,'query_source_records'))

    def test_reverse_relation(self):
        result=self.service.find_related_objects({'source_instance':'synthetic','object_type':'grid','object_id':'g2'},'substation','grid')
        self.assertEqual(result['status'],'ok',result)
        self.assertEqual(result['data']['objects'][0]['object_ref']['object_id'],'s1')

    def test_keyword_does_not_search_private_fields(self):
        result=self.service.find_business_objects('grid',query='secret')
        self.assertEqual(result['status'],'ok',result)
        self.assertEqual(result['data']['objects'],[])

if __name__=='__main__':unittest.main()
