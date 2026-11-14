import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from data_gateway.connection_secrets import lookup
from data_gateway.toolset_import import _failure_kind, _with_reachable, normalize_mcp_url, prepare_mcp_connection


class MCPImportFormTests(unittest.TestCase):
    def test_address_and_token_stay_out_of_the_contract_reference(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ', {'DATA_GATEWAY_STATE_DIR': directory}):
            connection = prepare_mcp_connection(
                {'url': 'http://127.0.0.1:18009/mcp', 'authorization': 'operator-token'},
                environment_id='synthetic', timeout=15)
            self.assertEqual(connection['url'], 'http://127.0.0.1:18009/mcp')
            self.assertNotIn('operator-token', str(connection))
            variable = connection['headers_env']['Authorization']
            self.assertEqual(lookup(variable), 'Bearer operator-token')
            self.assertEqual(oct(Path(directory, 'connection-secrets.json').stat().st_mode & 0o777), '0o600')

    def test_rejected_token_is_a_plain_message(self):
        request = httpx.Request('POST', 'http://127.0.0.1:18009/mcp')
        response = httpx.Response(401, request=request)
        error = httpx.HTTPStatusError('rejected', request=request, response=response)
        self.assertEqual(_failure_kind(error), 'auth')

        async def read(attempt):
            raise error

        async def run():
            with self.assertRaisesRegex(ValueError, '访问令牌'):
                await _with_reachable({'url': 'http://127.0.0.1:18009/mcp', 'headers_env': {}}, read)

        import asyncio
        asyncio.run(run())
        with self.assertRaisesRegex(ValueError, '不会补路径'):
            normalize_mcp_url('http://127.0.0.1:18009')
        self.assertEqual(normalize_mcp_url('http://127.0.0.1:18009/mcp'), 'http://127.0.0.1:18009/mcp')
