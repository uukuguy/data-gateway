import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from data_gateway.connection_secrets import lookup, save, validate_credential_variable
from data_gateway.contracts import ExternalMCPProvider
from data_gateway.toolset_import import normalize_mcp_url, prepare_mcp_connection
from data_gateway.toolset_registry import ExecutionBinding
from data_gateway.toolset_transports import transport_handler


class CredentialGuardTests(unittest.TestCase):
    FORBIDDEN = (
        'DATA_GATEWAY_TOKEN',
        'DATA_GATEWAY_MANAGEMENT_TOKEN',
        'DEEPSEEK_API_KEY',
        'AWS_SECRET_ACCESS_KEY',
        'PATH',
    )

    def test_forbidden_host_env_vars_are_rejected(self):
        with patch.dict(os.environ, {name: 'secret-value' for name in self.FORBIDDEN}):
            for name in self.FORBIDDEN:
                with self.subTest(name=name):
                    with self.assertRaises(ValueError):
                        validate_credential_variable(name)
                    with self.assertRaises(ValueError):
                        lookup(name)
                    with self.assertRaises(ValueError):
                        save(name, 'Bearer x')
                    with self.assertRaises(ValueError):
                        prepare_mcp_connection(
                            {'url': 'http://127.0.0.1:18009/mcp', 'headers_env': {'Authorization': name}},
                            environment_id='synthetic',
                            timeout=30,
                        )
                    with self.assertRaises(ValueError):
                        ExternalMCPProvider(
                            provider_id='ext',
                            label='Ext',
                            endpoint='http://127.0.0.1:18009/mcp',
                            headers_env={'Authorization': name},
                            adapter='tests.test_credential_guard:dummy_adapter',
                        )
                    with self.assertRaises(ValueError):
                        transport_handler(
                            ExecutionBinding(kind='http', target='conn/read', environment_id='synthetic'),
                            {},
                            {
                                'conn': {
                                    'kind': 'http',
                                    'base_url': 'http://team.test',
                                    'environment_id': 'synthetic',
                                    'headers_env': {'Authorization': name},
                                    'operations': {'read': {'method': 'POST', 'path': '/read'}},
                                }
                            },
                        )
                    with self.assertRaises(ValueError):
                        transport_handler(
                            ExecutionBinding(kind='mcp', target='conn/read', environment_id='synthetic'),
                            {},
                            {
                                'conn': {
                                    'kind': 'mcp',
                                    'url': 'http://127.0.0.1:18009/mcp',
                                    'environment_id': 'synthetic',
                                    'headers_env': {'Authorization': name},
                                }
                            },
                        )

    def test_allowed_external_credentials_and_secrets_work(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ,
            {'DATA_GATEWAY_STATE_DIR': str(Path(directory)), 'TABLE_MCP_AUTH': 'Bearer ok'},
        ):
            self.assertEqual(lookup('TABLE_MCP_AUTH'), 'Bearer ok')
            prepared = prepare_mcp_connection(
                {'url': 'http://127.0.0.1:18009/mcp', 'headers_env': {'Authorization': 'API_EXAMPLE_AUTH'}},
                environment_id='synthetic',
                timeout=30,
            )
            self.assertEqual(prepared['headers_env'], {'Authorization': 'API_EXAMPLE_AUTH'})

    def test_custom_name_only_reads_instance_store(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            'DATA_GATEWAY_STATE_DIR': directory, 'CUSTOM_KEY': 'host-value', 'MCP_AUTH_TEAM': 'external',
        }):
            self.assertIsNone(lookup('CUSTOM_KEY'))
            save('CUSTOM_KEY', 'instance-value')
            self.assertEqual(lookup('CUSTOM_KEY'), 'instance-value')
            self.assertEqual(lookup('MCP_AUTH_TEAM'), 'external')

    def test_link_local_metadata_ips_are_rejected(self):
        for url in (
            'http://169.254.169.254/latest/meta-data',
            'http://[fe80::1]/mcp',
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                normalize_mcp_url(url)
