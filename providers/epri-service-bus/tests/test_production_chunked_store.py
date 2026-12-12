import tempfile
import unittest
from pathlib import Path

from data_gateway.analysis_store import Store


class ProductionChunkedStoreTests(unittest.TestCase):
    def test_pages_keep_legacy_references_and_bound_disk_growth(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = Store(Path(temporary), 'fixture')
            query = store.put('production_query', {'fixture': True})
            old = store.put('dataset', {'rows': [{'valid': True, 'value': 0}], 'metadata': {}})
            previous = old
            for page in range(30):
                rows = [{'valid': True, 'value': page * 10 + i} for i in range(10)]
                previous, head = store.put_dataset_page(rows, {'page': page}, previous, query)
            self.assertEqual(head['row_count'], 301)
            self.assertEqual(len(store.get(previous, 'dataset')['data']['rows']), 301)
            self.assertEqual(store.get(old, 'dataset')['data']['rows'][0]['value'], 0)
            disk = sum(path.stat().st_size for path in store.path.glob('*.artifact'))
            legacy = sum(len(str([{'valid': True, 'value': i} for i in range((n+1)*10)]))
                         for n in range(30))
            self.assertLess(disk, legacy)

    def test_capacity_rejection_keeps_previous_pages(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = Store(Path(temporary), 'fixture', max_total_bytes=4096)
            query = store.put('production_query', {'fixture': True})
            first, _ = store.put_dataset_page([{'valid': True}], {}, None, query)
            with self.assertRaises(ValueError):
                store.put_dataset_page([{'valid': True, 'value': 'x' * 5000}], {}, first, query)
            self.assertEqual(len(store.get(first, 'dataset')['data']['rows']), 1)

class ProductionPageRetentionTests(unittest.TestCase):
    def test_only_expired_unreferenced_pages_are_removed(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temporary:
            store = Store(Path(temporary), 'fixture')
            query = store.put('production_query', {'fixture': True})
            with patch('data_gateway.analysis_store.time.time', return_value=1000):
                old, _ = store.put_dataset_page([{'valid': True}], {}, None, query)
                orphan, _ = store.put_dataset_page([{'valid': False}], {}, None, query)
            with patch('data_gateway.analysis_store.time.time', return_value=1100):
                live, _ = store.put_dataset_page([{'valid': True}], {}, old, query)
            result = store.collect_expired_production_pages(50, now=1120)
            self.assertEqual(result['references'], [orphan])
            self.assertEqual(store.get(live)['data']['rows'], [{'valid': True}, {'valid': True}])
            self.assertEqual(store.get(old)['data']['rows'], [{'valid': True}])
            self.assertEqual(store.get(query)['kind'], 'production_query')

    def test_non_dataset_artifact_reference_protects_expired_page(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temporary:
            store = Store(Path(temporary), 'fixture')
            query = store.put('production_query', {})
            with patch('data_gateway.analysis_store.time.time', return_value=1):
                page, _ = store.put_dataset_page([], {}, None, query)
            store.put('analysis', {'input_ref': page})
            self.assertEqual(store.collect_expired_production_pages(5, now=100)['removed'], 0)
            self.assertEqual(store.get(page)['data']['rows'], [])

    def test_collection_waits_for_inflight_branch_publication(self):
        import threading
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temporary:
            store = Store(Path(temporary), 'fixture')
            query = store.put('production_query', {})
            with patch('data_gateway.analysis_store.time.time', return_value=1):
                old, _ = store.put_dataset_page([{'valid': True}], {}, None, query)
            entered = threading.Event()
            collected = threading.Event()
            result = {}
            def collect():
                entered.set()
                result.update(store.collect_expired_production_pages(5, now=100))
                collected.set()
            with store._reference_guard():
                worker = threading.Thread(target=collect)
                worker.start()
                self.assertTrue(entered.wait(2))
                self.assertFalse(collected.wait(.05))
                child, _ = store.put_dataset_page([{'valid': True}], {}, old, query)
            worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(result['removed'], 0)
            self.assertEqual(len(store.get(child)['data']['rows']), 2)

    def test_collection_reclaims_capacity_for_new_page(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temporary:
            store = Store(Path(temporary), 'fixture', max_total_bytes=1800)
            query = store.put('production_query', {})
            with patch('data_gateway.analysis_store.time.time', return_value=1):
                page, _ = store.put_dataset_page([{'valid': True, 'value': 'x' * 600}], {}, None, query)
            with patch('data_gateway.analysis_store.time.time', return_value=8 * 86400):
                replacement, _ = store.put_dataset_page([{'valid': True, 'value': 'y' * 900}], {}, None, query)
            self.assertFalse(store._file(page, '.artifact').exists())
            self.assertEqual(len(store.get(replacement)['data']['rows']), 1)


    def test_pinned_branch_is_live_across_store_instances(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = Store(Path(temporary), 'fixture')
            other = Store(Path(temporary), 'fixture')
            query = store.put('production_query', {})
            first, _ = store.put_dataset_page([], {}, None, query)
            last, _ = store.put_dataset_page([], {}, first, query)
            with store.pin_dataset(last):
                assert other.collect_expired_production_pages(10, now=1e12)['removed'] == 0
            assert other.collect_expired_production_pages(10, now=1e12)['removed'] == 2
