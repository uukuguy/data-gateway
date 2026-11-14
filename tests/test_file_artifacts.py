import base64
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


class FileArtifactTests(unittest.TestCase):
    def test_stream_persistence_namespace_and_bounded_read(self):
        from data_gateway.file_artifacts import FileArtifacts
        with tempfile.TemporaryDirectory() as folder:
            store=FileArtifacts(folder,'provider:source-a')
            item=store.put(iter([b'a,b\n',b'1,2\n']),name='result.csv',media_type='text/csv',provenance={'job_id':'job'})
            self.assertEqual(item['sha256'],hashlib.sha256(b'a,b\n1,2\n').hexdigest())
            reopened=FileArtifacts(folder,'provider:source-a')
            page=reopened.read(item['artifact_id'],offset=0,limit=4)
            self.assertEqual(base64.b64decode(page['data_base64']),b'a,b\n')
            self.assertEqual(page['next_offset'],4)
            self.assertIsNone(reopened.read(item['artifact_id'],offset=4,limit=4)['next_offset'])
            with self.assertRaises(ValueError):FileArtifacts(folder,'provider:source-b').describe(item['artifact_id'])
            with self.assertRaises(ValueError):store.read('../outside')
            with self.assertRaises(ValueError):store.read(item['artifact_id'],offset=99)

    def test_failed_or_oversized_stream_never_publishes(self):
        from data_gateway.file_artifacts import FileArtifacts
        with tempfile.TemporaryDirectory() as folder:
            store=FileArtifacts(folder,'source',max_file_bytes=5,max_total_bytes=8)
            def broken():
                yield b'a'
                raise RuntimeError('interrupted')
            with self.assertRaises(RuntimeError):store.put(broken(),name='a.csv',media_type='text/csv')
            with self.assertRaises(ValueError):store.put([b'123456'],name='a.csv',media_type='text/csv')
            self.assertEqual(list(store.root.glob('*.json')),[])
            self.assertEqual(list(store.root.glob('*.part')),[])
            store.put([b'12345'],name='a.csv',media_type='text/csv')
            with self.assertRaises(ValueError):store.put([b'1234'],name='b.csv',media_type='text/csv')

    def test_expiry_and_cleanup_preserve_live_files(self):
        from data_gateway.file_artifacts import FileArtifacts
        with tempfile.TemporaryDirectory() as folder:
            store=FileArtifacts(folder,'source')
            with patch('data_gateway.file_artifacts.time.time',return_value=100):
                expired=store.put([b'a'],name='a.csv',media_type='text/csv',ttl_seconds=1)
                live=store.put([b'b'],name='b.csv',media_type='text/csv',ttl_seconds=10)
            with patch('data_gateway.file_artifacts.time.time',return_value=102):
                with self.assertRaises(ValueError):store.describe(expired['artifact_id'])
                self.assertEqual(store.cleanup()['removed'],1)
                self.assertEqual(store.describe(live['artifact_id'])['size_bytes'],1)

    def test_cleanup_reclaims_crash_leftovers(self):
        from data_gateway.file_artifacts import FileArtifacts
        with tempfile.TemporaryDirectory() as folder:
            store=FileArtifacts(folder,'source')
            (store.root/('a'*32+'.part')).write_bytes(b'partial')
            (store.root/('b'*32+'.data')).write_bytes(b'unpublished')
            store.cleanup()
            self.assertEqual(list(store.root.glob('*.part')),[])
            self.assertEqual(list(store.root.glob('*.data')),[])

    def test_new_write_reclaims_expired_capacity_without_manual_cleanup(self):
        from data_gateway.file_artifacts import FileArtifacts
        with tempfile.TemporaryDirectory() as folder:
            store=FileArtifacts(folder,'source',max_total_bytes=4)
            with patch('data_gateway.file_artifacts.time.time',return_value=100):
                old=store.put([b'1234'],name='old.csv',media_type='text/csv',ttl_seconds=1)
            with patch('data_gateway.file_artifacts.time.time',return_value=102):
                new=store.put([b'5678'],name='new.csv',media_type='text/csv')
                self.assertEqual(store.describe(new['artifact_id'])['size_bytes'],4)
            self.assertFalse(store._path(old['artifact_id'],'.data').exists())

    def test_cleanup_retains_ambiguous_metadata_and_does_not_block_new_writes(self):
        import json
        from data_gateway.file_artifacts import FileArtifacts
        with tempfile.TemporaryDirectory() as folder:
            store=FileArtifacts(folder,'source')
            item=store.put([b'keep'],name='a.csv',media_type='text/csv')
            path=store._path(item['artifact_id'],'.json')
            meta=json.loads(path.read_text());meta['expires_at']='unknown'
            path.write_text(json.dumps(meta))
            store.put([b'new'],name='b.csv',media_type='text/csv')
            self.assertEqual(store._path(item['artifact_id'],'.data').read_bytes(),b'keep')
            self.assertEqual(store.cleanup()['removed'],0)
