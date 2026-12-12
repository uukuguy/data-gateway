import unittest


class ReleaseRuntimeTests(unittest.TestCase):
    def test_public_platform_tools_execute_in_isolated_state(self):
        from data_gateway.release_check import check_runtime
        from unittest.mock import patch
        with patch.dict('os.environ', {'DATA_GATEWAY_SERIES_CATALOG': '/not/an/instance/file'}):
            report = check_runtime()
        self.assertEqual(report['series'], 'verified')
        self.assertEqual(report['status'], 'passed')
        self.assertEqual(report['transport'], 'stdio')
        self.assertEqual(report['business']['values'], [100, 120])
        self.assertTrue(report['business']['invalid_arguments_rejected'])
        self.assertEqual(set(report['called_tools']), {'discover_gateway','describe_gateway_contract','discover_business_services','discover_data_capabilities','check_gateway_contract'})
