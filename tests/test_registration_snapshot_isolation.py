"""Publication must not corrupt running calls or the last usable snapshot."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from data_gateway.instance_context import InstanceContext
from data_gateway.toolset_management import ToolsetManagement


started = released = None
calls = []


async def old_read():
    calls.append('old')
    started.set()
    await released.wait()
    return {'version': 'old'}


def new_read():
    calls.append('new')
    return {'version': 'new'}


def registration():
    return {'contract_version': 1, 'registration_id': 'snapshot.team',
            'id': 'snapshot', 'title': '快照验证', 'description': '完全合成的调用隔离验证',
            'provider': '研发测试', 'version': '1', 'tools': [{
                'id': 'read', 'name': 'snapshot_read', 'description': '读取合成版本标记',
                'input_schema': {'type': 'object', 'additionalProperties': False},
                'output_schema': {'type': 'object', 'required': ['version'],
                                  'properties': {'version': {'type': 'string'}}},
                'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'openWorldHint': False},
                'environment_required': False,
                'execution': {'kind': 'local', 'target': __name__ + ':old_read'}}]}


class RegistrationSnapshotIsolationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        config = self.root / 'gateway.json'
        config.write_text(json.dumps({'toolset_sources': [], 'limits': {'cache_path': None}}))
        self.manager = ToolsetManagement(InstanceContext.from_file(config), self.root / 'state')
        self.document = registration()
        self.manager.publish_contract(self.document)
        calls.clear()

    def test_inflight_call_finishes_old_implementation_after_publication(self):
        async def run():
            global started, released
            started, released = asyncio.Event(), asyncio.Event()
            old = self.manager.runtime
            task = asyncio.create_task(old.call('snapshot_read', {}))
            await asyncio.wait_for(started.wait(), 2)
            updated = deepcopy(self.document)
            updated['tools'][0]['execution']['target'] = __name__ + ':new_read'
            self.manager.publish_contract(updated)
            current = await self.manager.runtime.call('snapshot_read', {})
            released.set()
            previous = await asyncio.wait_for(task, 2)
            self.assertEqual(previous.structuredContent, {'version': 'old'})
            self.assertEqual(current.structuredContent, {'version': 'new'})
            self.assertEqual(calls, ['old', 'new'])
        asyncio.run(run())

    def test_persistence_failure_retains_active_file_and_runtime(self):
        before = self.manager.active.read_bytes()
        runtime = self.manager.runtime
        updated = deepcopy(self.document)
        updated['tools'][0]['execution']['target'] = __name__ + ':new_read'
        with patch.object(self.manager, '_write_active', side_effect=OSError('synthetic write failure')):
            with self.assertRaises(OSError):
                self.manager.publish_contract(updated)
        self.assertIs(self.manager.runtime, runtime)
        self.assertEqual(self.manager.active.read_bytes(), before)
        self.assertEqual(self.manager.export_contract(registration_id='snapshot.team')['version'], '1')
        restored = ToolsetManagement(self.manager.gateway, self.root / 'state')
        self.assertEqual(restored.generation, self.manager.generation)

    def test_disable_rejects_new_calls_but_does_not_cancel_inflight_work(self):
        async def run():
            global started, released
            started, released = asyncio.Event(), asyncio.Event()
            task = asyncio.create_task(self.manager.runtime.call('snapshot_read', {}))
            await asyncio.wait_for(started.wait(), 2)
            self.manager.set_activation(toolset_id='snapshot', enabled=False)
            with self.assertRaisesRegex(Exception, 'Unknown tool'):
                await self.manager.runtime.call('snapshot_read', {})
            released.set()
            self.assertEqual((await asyncio.wait_for(task, 2)).structuredContent, {'version': 'old'})
            self.assertEqual(calls, ['old'])
        asyncio.run(run())

    def test_caller_cancellation_is_not_retried(self):
        async def run():
            global started, released
            started, released = asyncio.Event(), asyncio.Event()
            task = asyncio.create_task(self.manager.runtime.call('snapshot_read', {}))
            await asyncio.wait_for(started.wait(), 2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertEqual(calls, ['old'])
        asyncio.run(run())
