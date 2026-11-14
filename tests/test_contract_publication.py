import asyncio
import json
import os
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from data_gateway.contract_publication import (
    ContractPublicationError, publish_contract, read_contract_updated_at,
)
from data_gateway.contracts import parse_time
from data_gateway.server import create_server
from data_gateway.service import Gateway


def _server(root):
    path = Path(root) / 'gateway.json'
    path.write_text(json.dumps({'limits': {'cache_path': None}}))
    return create_server(Gateway.from_file(path))


def _platform_tools(server):
    return server._tool_manager.platform.list_tools()


class ContractPublicationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.env = patch.dict(os.environ, {'DATA_GATEWAY_STATE_DIR': str(self.root)}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.server = _server(self.root)
        self.runtime = self.server.toolset_runtime
        self.platform = _platform_tools(self.server)
        self.path = self.root / 'contract-publication.json'

    def publish(self, instructions=None):
        return publish_contract(self.runtime, self.platform, self.server.instructions if instructions is None else instructions)

    def test_same_contract_keeps_the_saved_stamp(self):
        first = read_contract_updated_at()
        self.assertEqual(self.publish(), first)
        self.assertEqual(read_contract_updated_at(), first)
        self.assertRegex(first, r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}\+08:00')
        parse_time(first)

    def _assert_change_then_restore(self, mutate, revert):
        current = read_contract_updated_at()
        mutate()
        moved = self.publish()
        self.assertNotEqual(moved, current)
        revert()
        restored = self.publish()
        self.assertNotEqual(restored, moved)
        self.assertEqual(self.publish(), restored)

    def test_description_schema_selection_and_rules_move_the_stamp(self):
        tool = self.runtime.tools['discover_region_scopes']
        original = tool.definition
        cases = [
            replace(original, description=original.description + '。'),
            replace(original, input_schema={**original.input_schema, 'title': 'scope-contract-probe'}),
            replace(original, output_schema={**original.output_schema, 'title': 'scope-output-probe'}),
        ]
        for definition in cases:
            self._assert_change_then_restore(
                lambda definition=definition: setattr(tool, 'definition', definition),
                lambda: setattr(tool, 'definition', original))
        self._assert_change_then_restore(
            lambda: setattr(tool, 'selection', {'level': 'provider_fallback', 'fallback_order': 9}),
            lambda: setattr(tool, 'selection', {}))
        current = read_contract_updated_at()
        provider_tools = [t for t in self.runtime.tools.values() if (t.provider_metadata or {}).get('provider_id') == 'grid-default']
        original_relations = [(t, dict(t.provider_metadata)) for t in provider_tools]
        for t, metadata in original_relations:
            t.provider_metadata = {**metadata, 'role': '扩展'}
        try:
            moved = self.publish()
        finally:
            for t, metadata in original_relations:
                t.provider_metadata = metadata
        self.assertNotEqual(moved, current)
        restored = self.publish()
        self.assertNotEqual(restored, moved)
        self.assertEqual(self.publish(), restored)
        current = read_contract_updated_at()
        moved = self.publish('运行规则已变更')
        self.assertNotEqual(moved, current)
        restored = self.publish()
        self.assertNotEqual(restored, moved)
        self.assertEqual(self.publish(), restored)

    def test_business_data_sources_do_not_move_the_stamp(self):
        first = read_contract_updated_at()
        previous = list(self.runtime.data_sources)
        self.runtime.data_sources = [{'id': 'mutated', 'origin': 'synthetic', 'label': '业务数据变化'}]
        try:
            self.assertEqual(self.publish(), first)
        finally:
            self.runtime.data_sources = previous

    def test_published_set_change_moves_the_stamp(self):
        first = read_contract_updated_at()
        previous = set(self.runtime.published)
        self.runtime.published = previous - {'discover_region_scopes'}
        try:
            moved = self.publish()
            self.assertNotEqual(moved, first)
        finally:
            self.runtime.published = previous
        restored = self.publish()
        self.assertNotEqual(restored, moved)
        self.assertEqual(self.publish(), restored)

    def test_check_reads_the_saved_stamp_and_does_not_touch_business_data(self):
        saved = self.path.read_bytes()
        async def check():
            with patch.object(self.runtime, 'catalog', side_effect=AssertionError('catalog')):
                response = await self.server.call_tool('check_gateway_contract', {})
            self.assertFalse(response.isError)
            data = response.structuredContent['data']
            self.assertEqual(set(data), {'instance_id', 'contract_updated_at', 'mcp_services_revision'})
            self.assertEqual(data['contract_updated_at'], read_contract_updated_at())
            self.assertNotEqual(data['contract_updated_at'], response.structuredContent['provenance']['queried_at'])
            self.assertTrue(response.structuredContent['provenance']['request_id'])
            discovery = (await self.server.call_tool('discover_gateway', {})).structuredContent['data']
            full = (await self.server.call_tool('describe_gateway_contract', {})).structuredContent['data']
            sliced = (await self.server.call_tool('describe_gateway_contract', {'tool_name': 'discover_region_scopes'})).structuredContent['data']
            self.assertEqual(discovery['contract_updated_at'], data['contract_updated_at'])
            self.assertEqual(discovery['mcp_services_revision'], data['mcp_services_revision'])
            self.assertEqual(full['contract_updated_at'], data['contract_updated_at'])
            self.assertNotIn('contract_updated_at', discovery['instance'])
            self.assertNotIn('contract_updated_at', sliced)
            self.assertEqual(discovery['instance']['instance_id'], data['instance_id'])
            again = (await self.server.call_tool('check_gateway_contract', {})).structuredContent['data']
            self.assertEqual(again['contract_updated_at'], data['contract_updated_at'])
        asyncio.run(check())
        self.assertEqual(self.path.read_bytes(), saved)

    def test_unreadable_publication_is_an_error_and_does_not_mean_unchanged(self):
        saved = self.path.read_bytes()
        stamp = read_contract_updated_at()

        async def probe(prepare):
            prepare()
            response = await self.server.call_tool('check_gateway_contract', {})
            body = response.structuredContent
            self.assertTrue(response.isError)
            self.assertEqual(body['status'], 'error')
            self.assertIsNone(body['data'])
            self.assertNotIn(stamp, json.dumps(body['data']))
            self.assertEqual(body['gaps'][0]['reason'], 'contract_publication_unavailable')
            self.assertIn('不是契约未变化', body['gaps'][0]['message'])
            self.assertTrue(body['provenance']['request_id'])
            discovered = await self.server.call_tool('discover_gateway', {})
            self.assertTrue(discovered.isError)
            self.assertEqual(discovered.structuredContent['status'], 'error')
            self.assertIsNone(discovered.structuredContent['data'])

        def missing():
            self.path.unlink()

        def corrupt():
            self.path.write_text('{', encoding='utf-8')

        def linked():
            self.path.unlink()
            self.path.symlink_to(self.root / 'elsewhere.json')

        try:
            for prepare in (missing, corrupt, linked):
                with self.subTest(prepare=prepare.__name__):
                    asyncio.run(probe(prepare))
                    if prepare is missing:
                        self.assertFalse(self.path.exists())
                    elif prepare is corrupt:
                        self.assertEqual(self.path.read_text(encoding='utf-8'), '{')
                    else:
                        self.assertTrue(self.path.is_symlink())
        finally:
            if self.path.is_symlink() or self.path.exists():
                self.path.unlink()
            self.path.write_bytes(saved)

    def test_corrupt_record_can_be_republished_but_check_does_not_rewrite_it(self):
        self.path.write_text('{"fingerprint":', encoding='utf-8')
        with self.assertRaises(ContractPublicationError):
            read_contract_updated_at()
        stamp = self.publish()
        self.assertEqual(read_contract_updated_at(), stamp)
        parse_time(stamp)
