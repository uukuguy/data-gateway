import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from epri_service_bus.model_sources import ModelSources


class UncachedSearchTests(unittest.TestCase):
    def test_unbuilt_search_reads_source_without_building_index(self):
        with tempfile.TemporaryDirectory() as root:
            models = ModelSources({'prod': {'origin': 'production', 'host': 'fixture.invalid', 'tables': {
                'GRID': {'service': 'dcloud.model.common.ConModel', 'columns': ['ID', 'NAME']}}}}, Path(root))
            page = {'rows': [{'ID': 'A', 'NAME': '电网'}], 'source_cells': [{'ID': 'A', 'NAME': '电网'}],
                    'reported_count': 1, 'next_page': None, 'read_at': '2026-11-09T00:00:00Z'}
            with patch.object(models, 'query', return_value=page) as query:
                result = models.search('prod', query='电网', table='GRID', source_lookup=True)
            self.assertTrue(query.called)
            self.assertEqual(result['objects'][0]['object_id'], 'A')
            self.assertEqual(result['read_from'], 'source')
            self.assertTrue(result['source_accessed'])
            self.assertFalse(models.index_state('prod', 'GRID')['complete'])

    def test_source_error_is_not_empty_success(self):
        from epri_service_bus.measurement import SourceError
        with tempfile.TemporaryDirectory() as root:
            models = ModelSources({'prod': {'origin': 'production', 'host': 'fixture.invalid', 'tables': {
                'GRID': {'service': 'dcloud.model.common.ConModel', 'columns': ['ID', 'NAME']}}}}, Path(root))
            with patch.object(models, 'query', side_effect=SourceError('source_timeout', 'fixture')):
                with self.assertRaises(SourceError):
                    models.search('prod', table='GRID', source_lookup=True)

    def test_dictionary_query_uses_source_fields_and_escaped_literal(self):
        import json
        from epri_service_bus.source_directory import SourceDirectory
        calls = []
        class Transport:
            def _exchange(self, command, timeout=None):
                calls.append(command.decode())
                return json.dumps({'code': 200, 'data': {'count': 1, 'values': [
                    {'TABLE_NAME_ENG': 'GRID', 'TABLE_NAME_CHN': "O'Brien", 'OBJECT_CODE': 'G'}]}}).encode() + b'\ndubbo>'
        with tempfile.TemporaryDirectory() as root:
            models = ModelSources({'prod': {'origin': 'production', 'host': 'fixture.invalid', 'tables': {}}}, Path(root), lambda c: Transport())
            directory = SourceDirectory(models)
            found = directory.search('prod', 'tables', query="O'Brien", source_lookup=True)
            self.assertEqual(found['objects'][0]['object_id'], 'GRID')
            self.assertEqual(found['total'], 1)
            self.assertIn("O''Brien", calls[0])
            self.assertIn('TABLE_NAME_CHN LIKE', calls[0])
            self.assertNotIn(' OR NAME LIKE', calls[0])
            self.assertFalse(directory.index_state('prod', 'SG_META_TABLE')['complete'])

    def test_complete_cache_can_be_reused_or_explicitly_bypassed(self):
        with tempfile.TemporaryDirectory() as root:
            models = ModelSources({'prod': {'origin': 'production', 'host': 'fixture.invalid', 'tables': {
                'GRID': {'service': 'dcloud.model.common.ConModel', 'columns': ['ID', 'NAME']}}}}, Path(root))
            page = {'rows': [{'ID': 'A', 'NAME': '电网'}], 'source_cells': [{'ID': 'A', 'NAME': '电网'}],
                    'reported_count': 1, 'next_page': None, 'read_at': '2026-11-09T00:00:00Z'}
            with patch.object(models, 'query', return_value=page):
                models.refresh('prod', 'GRID')
            with patch.object(models, 'query', return_value=page) as query:
                self.assertEqual(models.search('prod', table='GRID', source_lookup=True)['read_from'], 'local_index')
                query.assert_not_called()
                self.assertEqual(models.search('prod', table='GRID', source_lookup='force')['read_from'], 'source')
                self.assertEqual(query.call_count, 1)
