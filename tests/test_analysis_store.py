import json
import os
import tempfile
import unittest
from pathlib import Path

from data_gateway.analysis_store import ReferenceError, Store


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root, 'a')
        self.ref = self.store.put('plan', {'x': 1})

    def test_persistence(self):
        self.assertEqual(Store(self.root, 'a').get(self.ref)['data'], {'x': 1})

    def test_namespace(self):
        with self.assertRaises(ReferenceError): Store(self.root, 'b').get(self.ref)

    def test_path(self):
        with self.assertRaises(ReferenceError): self.store.get('../bad')
        with self.assertRaises(ReferenceError): self.store.update_job('../bad', state='running')

    def test_integrity(self):
        self.store._file(self.ref, '.artifact').write_text('{}')
        with self.assertRaises(ReferenceError): self.store.get(self.ref)

    def test_parent_validation(self):
        with self.assertRaises(ReferenceError): self.store.put('x', {}, ['a'*64])
        self.assertEqual(self.store.get(self.store.put('x', {}, [self.ref]))['parents'], [self.ref])

    def test_total_budget(self):
        small = Store(self.root, 'small', max_bytes=1000, max_total_bytes=200)
        with self.assertRaises(ValueError): small.put('x', {'data': 'x'*300})

    def test_artifact_budget(self):
        small = Store(self.root, 'small', max_bytes=100)
        with self.assertRaises(ValueError): small.put('x', {'data': 'x'*200})

    def test_plan_kind(self):
        with self.assertRaises(ReferenceError): self.store.create_job(self.store.put('other', {}))

    def test_immutable_fields(self):
        job = self.store.create_job(self.ref)
        with self.assertRaises(ValueError): self.store.update_job(job['job_ref'], plan_ref='x')

    def test_transition(self):
        ref = self.store.create_job(self.ref)['job_ref']
        self.store.update_job(ref, state='running')
        self.store.update_job(ref, state='succeeded')
        with self.assertRaises(ValueError): self.store.update_job(ref, state='running')

    def test_checkpoint_and_resume(self):
        ref = self.store.create_job(self.ref)['job_ref']
        self.store.update_job(ref, state='running')
        self.store.update_job(ref, state='queued', next_step=1)
        job = self.store.update_job(ref, state='running')
        self.assertEqual((job['state'], job['next_step']), ('running', 1))

    def test_cancel_wins(self):
        ref = self.store.create_job(self.ref)['job_ref']
        self.store.update_job(ref, state='running')
        self.store.cancel_job(ref)
        job = self.store.update_job(ref, state='succeeded', next_step=9)
        self.assertEqual((job['state'], job['next_step']), ('cancelled', 0))

    def test_dead_owner_and_progress(self):
        ref = self.store.create_job(self.ref)['job_ref']
        self.store.update_job(ref, state='running', next_step=2, outputs={'x': self.ref})
        path = self.store._file(ref, '.job')
        job = json.loads(path.read_text()); job['owner_pid'] = 99999999
        path.write_text(json.dumps(job))
        recovered = Store(self.root, 'a').get_job(ref)
        self.assertEqual((recovered['state'], recovered['next_step'], recovered['outputs']), ('interrupted', 2, {'x': self.ref}))
        self.assertEqual(self.store.cancel_job(ref)['state'], 'cancelled')

    def test_live_owner(self):
        ref = self.store.create_job(self.ref)['job_ref']
        self.store.update_job(ref, state='running')
        self.assertEqual(Store(self.root, 'a').get_job(ref)['state'], 'running')

    def test_lock(self):
        ref = self.store.create_job(self.ref)['job_ref']
        with self.store.exclusive_job(ref):
            with self.assertRaises(RuntimeError):
                with self.store.exclusive_job(ref): pass

    def test_permissions(self):
        self.assertEqual(self.store._file(self.ref, '.artifact').stat().st_mode & 0o777, 0o600)


if __name__ == '__main__': unittest.main()

class ProcessIdentityTests(unittest.TestCase):
    def test_own_identity_is_reused_but_foreign_identity_is_rechecked(self):
        from unittest.mock import patch
        import data_gateway.analysis_store as module
        with patch.object(module,'_self_identity',(None,None)), patch.object(module.os,'getpid',return_value=123), patch.object(module.os,'kill'), patch.object(module,'_token',return_value='start') as token:
            for _ in range(3):self.assertTrue(module._alive(123,'start'))
            self.assertEqual(token.call_count,1)
            self.assertFalse(module._alive(123,'old-start'))
            module._alive(456,'start');module._alive(456,'start')
            self.assertEqual(token.call_count,3)

    def test_fork_pid_and_failed_identity_lookup_do_not_reuse_parent_identity(self):
        from unittest.mock import patch
        import data_gateway.analysis_store as module
        with patch.object(module,'_self_identity',(123,'parent')), patch.object(module.os,'getpid',return_value=456), patch.object(module.os,'kill'), patch.object(module,'_token',side_effect=[None,'child']) as token:
            self.assertTrue(module._alive(456,'parent'))  # Unknown token retains conservative liveness.
            self.assertFalse(module._alive(456,'parent'))
            self.assertEqual(token.call_count,2)
