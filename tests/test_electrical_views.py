import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_electrical_structure import source_model
from data_gateway.measurement import SourceError


class FrozenViewTests(unittest.TestCase):
    def setUp(self):
        from data_gateway.electrical_views import FrozenViews
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = FrozenViews(Path(self.tmp.name), max_bytes=5_000_000, ttl_seconds=60)

    def test_child_has_same_baseline_and_complete_reference_closure(self):
        root = self.store.publish(source_model(), 'fixture')
        groups = self.store.read(root['view_ref'], 'groups')['records']
        station = next(g for g in groups if g['legacy_object_ref'] == 'station:s1')
        child = self.store.child(root['view_ref'], station['id'], root['model_revision'])
        self.assertEqual(child['model_revision'], root['model_revision'])
        self.assertNotEqual(child['view_ref'], root['view_ref'])
        streams = {s: self.store.read(child['view_ref'], s)['records'] for s in child['streams']}
        ports = {p['id'] for p in streams['ports']}
        nodes = {n['id'] for n in streams['connectivity_nodes']}
        self.assertTrue(all(c['port_id'] in ports and c['connectivity_node_id'] in nodes for c in streams['connections']))
        self.assertTrue(streams['boundaries'])
        self.assertNotIn('loads:load', {d['legacy_object_ref'] for d in streams['devices']})
        self.assertIn('windings:w2', {d['legacy_object_ref'] for d in streams['devices']})

    def test_cursor_replay_wrong_stream_and_wrong_view(self):
        root = self.store.publish(source_model(), 'fixture')
        page = self.store.read(root['view_ref'], 'devices', limit=2)
        cursor = page['next_cursor']
        self.assertIsNotNone(cursor)
        self.assertEqual(self.store.read(root['view_ref'], 'devices', cursor, 2),
                         self.store.read(root['view_ref'], 'devices', cursor, 2))
        with self.assertRaises(SourceError) as caught:
            self.store.read(root['view_ref'], 'ports', cursor, 2)
        self.assertEqual(caught.exception.reason, 'invalid_cursor')
        with self.assertRaises(SourceError):
            self.store.read(root['view_ref'], 'devices', cursor[:-2] + 'xx', 2)
        items = page['records']
        while cursor:
            page = self.store.read(root['view_ref'], 'devices', cursor, 2)
            items.extend(page['records']); cursor = page['next_cursor']
        self.assertEqual(len(items), page['total_count'])
        self.assertEqual(len({x['id'] for x in items}), len(items))
        self.assertTrue(page['complete'])

    def test_old_view_survives_source_change_and_store_restart(self):
        from data_gateway.electrical_views import FrozenViews
        root = self.store.publish(source_model(), 'fixture')
        before = self.store.read(root['view_ref'], 'connections')
        changed = source_model(); changed['source_records']['topology'][0]['FIRST_NODE_ID'] = 'n2'
        newer = self.store.publish(changed, 'fixture')
        self.assertNotEqual(root['model_revision'], newer['model_revision'])
        restarted = FrozenViews(self.store.root, max_bytes=5_000_000, ttl_seconds=60)
        self.assertEqual(before, restarted.read(root['view_ref'], 'connections'))
        with self.assertRaises(SourceError) as caught:
            restarted.child(root['view_ref'], 'bad', newer['model_revision'])
        self.assertEqual(caught.exception.reason, 'revision_mismatch')

    def test_expiry_and_bad_reference_are_explicit(self):
        root = self.store.publish(source_model(), 'fixture')
        with patch('data_gateway.electrical_views.time.time', return_value=root['expires_at'] + 1):
            with self.assertRaises(SourceError) as caught:
                self.store.read(root['view_ref'], 'devices')
            self.assertEqual(caught.exception.reason, 'view_expired')
        with self.assertRaises(SourceError):
            self.store.read('../../something', 'devices')

    def test_budget_is_enforced_without_publishing_partial_view(self):
        self.store.max_bytes = 100
        with self.assertRaises(SourceError) as caught:
            self.store.publish(source_model(), 'fixture')
        self.assertEqual(caught.exception.reason, 'view_budget_exceeded')
        self.assertEqual(list(self.store.root.glob('*.sqlite')), [])
        self.assertEqual(list(self.store.root.glob('*.building')), [])

    def test_new_capture_does_not_evict_an_unexpired_reference(self):
        root = self.store.publish(source_model(), 'fixture')
        before = self.store.read(root['view_ref'], 'devices')
        size = sum(p.stat().st_size for p in self.store.root.glob('*.sqlite'))
        self.store.max_bytes = size + 1024
        changed = source_model()
        changed['source_records']['lines'][0]['NAME'] = 'Changed name'
        with self.assertRaises(SourceError) as caught:
            self.store.publish(changed, 'fixture')
        self.assertEqual(caught.exception.reason, 'view_budget_exceeded')
        self.assertEqual(self.store.read(root['view_ref'], 'devices'), before)

    def test_exact_source_locator_returns_local_read_without_scanning_source(self):
        root = self.store.publish(source_model(), 'fixture')
        refs = [{'source_instance':'fixture','object_type':'line','object_id':'l'},
                {'source_instance':'other','object_type':'line','object_id':'l'},
                {'source_instance':'fixture','object_type':'line','object_id':'absent'}]
        located = self.store.locate(root['view_ref'], refs, root['model_revision'])
        one, foreign, absent = located['results']
        self.assertEqual(one['status'], 'located')
        self.assertEqual(foreign['status'], 'source_mismatch')
        self.assertEqual(absent['status'], 'not_in_frozen_model')
        self.assertEqual(one['matches'][0]['source_ref']['table'], 'SG_DEV_ACLINE_B')
        action = one['matches'][0]['read_action']
        page = self.store.read(**action['arguments'])
        self.assertIn(one['matches'][0]['element_id'], {r['id'] for r in page['records']})
        self.assertEqual(page['model_revision'], root['model_revision'])
        with self.assertRaises(SourceError):
            self.store.locate(root['view_ref'], refs, 'wrong-version')

    def test_locator_reports_outside_current_view_and_preserves_all_results(self):
        root = self.store.publish(source_model(), 'fixture')
        station = next(g for g in self.store.read(root['view_ref'], 'groups')['records'] if g['legacy_object_ref']=='station:s1')
        child = self.store.child(root['view_ref'], station['id'], root['model_revision'])
        result = self.store.locate(child['view_ref'], [{'source_instance':'fixture','object_type':'load','object_id':'load'}], root['model_revision'])
        self.assertEqual(result['returned_count'], 1)
        self.assertEqual(result['results'][0]['status'], 'outside_current_view')
        self.assertTrue(result['results'][0]['matches'])
