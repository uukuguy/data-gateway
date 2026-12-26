import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from data_gateway.service import Gateway
from data_gateway.toolset_management import ToolsetManagement
from data_gateway.contract_publication import publication_path


class PublicationTransactionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.environment = patch.dict('os.environ', {'DATA_GATEWAY_STATE_DIR': str(self.root / 'state')})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        config = self.root / 'gateway.json'
        config.write_text(json.dumps({'limits': {'cache_path': None}, 'toolset_sources': []}))
        self.gateway = Gateway.from_file(config)
        self.manager = ToolsetManagement(self.gateway, self.root / 'state')
        self.manager.state.mkdir(parents=True, exist_ok=True)
        self.manager._write_active(self.manager.entries)
        path = publication_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('original')

    def test_contract_write_failure_preserves_active_and_runtime(self):
        before = self.manager.active.read_text()
        runtime = self.manager.runtime
        def fail(candidate):
            publication_path().write_text('partial')
            raise OSError('failed')
        self.manager.before_activate = fail
        with self.assertRaises(OSError):
            self.manager._commit_candidate(object(), [])
        self.assertEqual(self.manager.active.read_text(), before)
        self.assertEqual(publication_path().read_text(), 'original')
        self.assertIs(self.manager.runtime, runtime)

    def test_active_write_failure_restores_contract(self):
        before = self.manager.active.read_text()
        self.manager.before_activate = lambda candidate: publication_path().write_text('new')
        with patch.object(self.manager, '_write_active', side_effect=OSError('active failed')):
            with self.assertRaises(OSError):
                self.manager._commit_candidate(object(), [])
        self.assertEqual(self.manager.active.read_text(), before)
        self.assertEqual(publication_path().read_text(), 'original')

    def test_clean_start_does_not_wait_for_deployer_publication_lock(self):
        # The deployment process owns publish.lock until the new MCP is ready.
        with self.manager._exclusive_publication(), patch.object(
                ToolsetManagement, '_exclusive_publication', side_effect=AssertionError("startup deadlock")):
            restarted = ToolsetManagement(self.gateway, self.root / 'state')
        self.assertEqual(restarted.entries, self.manager.entries)

    def test_restart_recovers_interrupted_transaction(self):
        active = self.manager.active.read_text()
        journal = self.manager.state / 'publication-transaction.json'
        journal.write_text(json.dumps({'active': active, 'contract': 'original',
                                      'contract_path': str(publication_path().resolve())}))
        self.manager.active.write_text('{}')
        publication_path().write_text('new')
        ToolsetManagement(self.gateway, self.root / 'state')
        self.assertEqual(self.manager.active.read_text(), active)
        self.assertEqual(publication_path().read_text(), 'original')
        self.assertFalse(journal.exists())

    def test_cleanup_failure_restores_both_files(self):
        journal = self.manager.state / 'publication-transaction.json'
        before = self.manager.active.read_bytes()
        self.manager.before_activate = lambda _: publication_path().write_text('new')
        unlink = Path.unlink
        def fail_once(path, *args, **kwargs):
            if path == journal and publication_path().read_text() == 'new':
                raise OSError('injected unlink failure')
            return unlink(path, *args, **kwargs)
        with patch.object(Path, 'unlink', fail_once), self.assertRaisesRegex(OSError, 'injected'):
            self.manager._commit_candidate(object(), [{'path': 'candidate'}])
        self.assertEqual(self.manager.active.read_bytes(), before)
        self.assertEqual(publication_path().read_text(), 'original')
        self.assertFalse(journal.exists())

    def test_wrong_configuration_cannot_consume_recovery(self):
        journal = self.manager.state / 'publication-transaction.json'
        journal.write_text(json.dumps(dict(base='other', active=None, contract=None,
                                           contract_path=str(publication_path().resolve()))))
        with self.assertRaisesRegex(ValueError, 'configuration'):
            ToolsetManagement(self.gateway, self.root / 'state')
        self.assertTrue(journal.exists())
        self.assertTrue(self.manager.active.exists())
        self.assertEqual(publication_path().read_text(), 'original')

    def test_single_file_failure_after_replace(self):
        before = self.manager.active.read_bytes()
        with patch.object(self.manager, '_sync_directory', side_effect=OSError('sync failed')):
            with self.assertRaisesRegex(OSError, 'sync failed'):
                self.manager._commit_candidate(object(), [{'path': 'candidate'}])
        self.assertEqual(self.manager.active.read_bytes(), before)

    def test_failure_after_journal_unlink_restores_checkpoint(self):
        from data_gateway.atomic_files import sync_directory
        before = self.manager.active.read_bytes()
        self.manager.before_activate = lambda _: publication_path().write_text('new')
        def fail_once(path):
            if path == self.manager.state and publication_path().read_text() == 'new':
                raise OSError('journal sync failed')
            return sync_directory(path)
        with patch('data_gateway.toolset_management.sync_directory', side_effect=fail_once):
            with self.assertRaisesRegex(OSError, 'journal sync failed'):
                self.manager._commit_candidate(object(), [{'path': 'candidate'}])
        self.assertEqual(self.manager.active.read_bytes(), before)
        self.assertEqual(publication_path().read_text(), 'original')

    def test_second_interruption_leaves_replayable_checkpoint(self):
        from data_gateway.atomic_files import atomic_write_text
        journal = self.manager.state/'publication-transaction.json'
        before = self.manager.active.read_text()
        journal.write_text(json.dumps(dict(base=self.manager.fingerprint, active=before,
            contract='original', contract_path=str(publication_path().resolve()))))
        self.manager.active.write_text('{}')
        publication_path().write_text('new')
        def interrupt(path, *args, **kwargs):
            if path == publication_path():
                raise OSError('second interruption')
            return atomic_write_text(path, *args, **kwargs)
        with patch('data_gateway.toolset_management.atomic_write_text', side_effect=interrupt):
            with self.assertRaisesRegex(OSError, 'second interruption'):
                ToolsetManagement(self.gateway, self.root/'state')
        self.assertTrue(journal.exists())
        self.assertEqual(self.manager.active.read_text(), before)
        ToolsetManagement(self.gateway, self.root/'state')
        self.assertFalse(journal.exists())
        self.assertEqual(publication_path().read_text(), 'original')
