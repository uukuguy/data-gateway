import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


class CacheStartupControlTests(unittest.TestCase):
    def test_release_verification_can_skip_background_build_without_changing_settings(self):
        from data_gateway import server
        gateway = SimpleNamespace(catalog=SimpleNamespace(settings=SimpleNamespace(external_mcp=None)))
        for enabled in ('0', '1'):
            with self.subTest(enabled=enabled), \
                 patch.dict(os.environ, {'DATA_GATEWAY_AGGREGATE_AUTOSTART':enabled}), \
                 patch.object(server.InstanceContext, 'from_file', return_value=gateway), \
                 patch.object(server, '_start_aggregate_cache') as start, \
                 patch.object(server, 'create_server', return_value=Mock()):
                server.main(['--transport','stdio'])
                self.assertEqual(start.call_count, int(enabled))
