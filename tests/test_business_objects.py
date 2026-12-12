import sqlite3
import tempfile
import unittest
from pathlib import Path

from data_gateway.business import BusinessObjects
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver


class BusinessObjectsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        path = Path(self.temp.name) / 'objects.sqlite'
        with sqlite3.connect(path) as c:
            c.executescript('''
                CREATE TABLE SG_CON_SUBSTATION_B(ID TEXT PRIMARY KEY, NAME TEXT, PG_ID TEXT);
                INSERT INTO SG_CON_SUBSTATION_B VALUES ('01','同名站','missing'),('02','同名站',NULL);
                CREATE TABLE SG_CON_PLANT_B(ID TEXT PRIMARY KEY, NAME TEXT);
                INSERT INTO SG_CON_PLANT_B VALUES ('01','电厂');
                CREATE TABLE SG_DEV_ACLINE_B(ID TEXT PRIMARY KEY, NAME TEXT, START_ST_ID TEXT, END_ST_ID TEXT);
                INSERT INTO SG_DEV_ACLINE_B VALUES ('L1','测试线路','01','02');
                CREATE TABLE SG_CON_PWRGRID_B(ID TEXT PRIMARY KEY, NAME TEXT, PARENT_ID TEXT);
            ''')
        self.backend = DatabaseBackend(SQLiteDriver(path), source_id='fixture', schemas=['main'])
        self.service = BusinessObjects(self.backend, schema='main')

    def test_same_name_returns_candidates_without_auto_resolution(self):
        data = self.service.find('substation', name='同名站', limit=1)
        self.assertEqual(len(data['objects']), 1)
        self.assertEqual(data['next_offset'], 1)
        self.assertFalse(data['auto_selected'])
        self.assertEqual(data['objects'][0]['object_ref']['object_id'], '01')

    def test_keyword_discovery_returns_candidates_without_selection(self):
        page=self.service.find('substation',query='同名')
        self.assertEqual(len(page['objects']),2)
        self.assertFalse(page['auto_selected'])
        self.assertEqual(self.service.find('substation',query="' OR 1=1 --")['objects'],[])

    def test_source_and_type_are_part_of_identity(self):
        ref = {'source_instance':'other','object_type':'substation','object_id':'01'}
        with self.assertRaises(ValueError): self.service.get(ref)
        ref['source_instance'] = 'fixture'
        self.assertEqual(self.service.get(ref)['object']['name'], '同名站')
        ref['object_type'] = 'plant'
        self.assertEqual(self.service.get(ref)['object']['name'], '电厂')

    def test_polymorphic_station_reference_remains_ambiguous(self):
        data = self.service.get({'source_instance':'fixture','object_type':'line','object_id':'L1'})
        relations = {r['relation']: r for r in data['relations']}
        self.assertEqual(relations['start_station']['status'], 'ambiguous')
        self.assertEqual(len(relations['start_station']['targets']), 2)
        self.assertEqual(relations['end_station']['status'], 'resolved')
        self.assertFalse(data['electrical_topology_verified'])

    def test_dangling_relation_and_missing_object_are_not_empty_success(self):
        data = self.service.get({'source_instance':'fixture','object_type':'substation','object_id':'01'})
        self.assertEqual(data['relations'][0]['status'], 'unresolved')
        data = self.service.get({'source_instance':'fixture','object_type':'substation','object_id':'absent'})
        self.assertIsNone(data['object'])
        self.assertEqual(data['gaps'][0]['reason'], 'object_not_found')

    def test_reverse_relation_keeps_polymorphic_ambiguity(self):
        ref={'source_instance':'fixture','object_type':'substation','object_id':'01'}
        result=self.service.reverse(ref, 'line', 'start_station')
        self.assertEqual(result['objects'][0]['name'],'测试线路')
        self.assertFalse(result['target_identity_unambiguous'])
        with self.assertRaises(ValueError):self.service.reverse(ref,'line','invented')

    def test_catalog_does_not_claim_model_or_history_complete(self):
        data = self.service.discover()
        services = {s['id']:s for s in data['services']}
        self.assertEqual(services['network_model']['implementation'], 'partial')
        types = {t['object_type']:t for t in data['object_types']}
        self.assertTrue(types['substation']['queryable'])
        self.assertFalse(types['generator']['queryable'])
        self.assertFalse(data['requested_window_verified'])

    def test_discovery_checks_relation_columns_without_resolving_records(self):
        from unittest.mock import patch
        with patch.object(self.backend, 'query_records', side_effect=AssertionError('unexpected read')):
            types = {t['object_type']: t for t in self.service.discover()['object_types']}
        self.assertTrue(types['plant']['queryable'])
        self.assertEqual(types['plant']['direct_relations'][0]['schema_status'], 'relation_field_missing')
        self.assertEqual(types['line']['direct_relations'][0]['schema_status'], 'schema_ready')
        self.assertEqual(types['generator']['direct_relations'][0]['schema_status'], 'source_unavailable')
        self.assertIsNone(types['generator']['direct_relations'][0]['source_field_present'])
        self.assertFalse(any(r['relationship_verified'] for t in types.values() for r in t['direct_relations']))

    def test_invalid_kind_and_unbounded_name_input_rejected(self):
        with self.assertRaises(ValueError): self.service.find('arbitrary_table')
        with self.assertRaises(ValueError): self.service.find('line', limit=100000)

    def test_cataloged_but_unmounted_objects_are_not_queryable(self):
        from dataclasses import replace
        from unittest.mock import patch
        from data_gateway.measurement import SourceError
        tables = [replace(t, available=False) for t in self.backend._catalog()]
        with patch.object(self.backend, '_catalog', return_value=tables):
            self.assertFalse(any(t['queryable'] for t in self.service.discover()['object_types']))
            with self.assertRaises(SourceError): self.service.find('substation')

    def test_mcp_name_argument_is_forwarded_without_dispatch_collision(self):
        import asyncio
        import json
        from data_gateway.service import Gateway
        from data_gateway.contracts import result
        from data_gateway.server import create_server
        calls = []
        def find(**kwargs):
            calls.append(kwargs)
            return result('ok', self.service.find(**kwargs))
        config=Path(self.temp.name)/'gateway.json'
        database={'driver':'sqlite','source_id':'fixture','data_path':'objects.sqlite','schemas':['main'],'origin':'synthetic'}
        from tests.binding_fixture import isolated_state, write_saved_binding
        write_saved_binding(Path(self.temp.name), database)
        config.write_text(json.dumps({'data_backend':'database','database':database,'limits':{'cache_path':None}}))
        gateway=Gateway.from_file(config)
        gateway.find_business_objects=find
        async def invoke():
            with isolated_state(Path(self.temp.name)):
                return await create_server(gateway).call_tool('find_business_objects', {'object_type':'substation','name':'同名站'})
        asyncio.run(invoke())
        self.assertEqual(calls[0]['name'], '同名站')
