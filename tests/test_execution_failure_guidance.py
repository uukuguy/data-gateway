"""Published guidance must explain recovery and participate in contract identity."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from data_gateway.registered_contracts import RegisteredContracts, full_contract_rules, published_runtime_rules

class ExecutionGuidanceTests(unittest.TestCase):
    def test_published_rules_explain_failure_recovery_and_execution_cost(self):
        rules=published_runtime_rules()
        from epri_service_bus.tool_guidance import usage_for
        from epri_service_bus.failure_guidance import failure
        usage = usage_for('epri_test_measurements', 'query_measurement_history')
        self.assertIn('metadata.series_kind', usage['reference_rules'])
        diagnostic = failure('production_fetch', TimeoutError())['provenance']['execution_diagnostics']
        self.assertIn('retry_policy', diagnostic)
        self.assertIn('超时不等于无数据或远端已取消', usage['failure_rules'])
        self.assertIn('LIMIT不限制扫描量', usage['performance_rules'])
        self.assertIn(rules['provider_descriptions'], full_contract_rules())

    def test_guidance_changes_change_contract_revision(self):
        runtime=SimpleNamespace(catalog=lambda:[],tools={},schemas={},concepts={})
        before=RegisteredContracts(runtime,[]).revision
        rules=published_runtime_rules();rules['provider_descriptions']='revised recovery instructions'
        with patch('data_gateway.registered_contracts.published_runtime_rules',return_value=rules):
            after=RegisteredContracts(runtime,[]).revision
        self.assertNotEqual(before,after)
