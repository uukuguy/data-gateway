"""Published guidance must explain recovery and participate in contract identity."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from data_gateway.registered_contracts import RegisteredContracts, full_contract_rules, published_runtime_rules

class ExecutionGuidanceTests(unittest.TestCase):
    def test_published_rules_explain_failure_recovery_and_execution_cost(self):
        rules=published_runtime_rules()
        self.assertIn('metadata.series_kind',rules['tool_usage'])
        self.assertIn('retry_policy',rules['failure_diagnostics'])
        self.assertIn('超时不证明源端已取消',rules['failure_diagnostics'])
        self.assertIn('LIMIT只约束返回规模',rules['execution_performance'])
        self.assertIn(rules['failure_diagnostics'],full_contract_rules())

    def test_guidance_changes_change_contract_revision(self):
        runtime=SimpleNamespace(catalog=lambda:[],tools={},schemas={},concepts={})
        before=RegisteredContracts(runtime,[]).revision
        rules=published_runtime_rules();rules['failure_diagnostics']='revised recovery instructions'
        with patch('data_gateway.registered_contracts.published_runtime_rules',return_value=rules):
            after=RegisteredContracts(runtime,[]).revision
        self.assertNotEqual(before,after)
