import unittest
from unittest.mock import Mock
from data_gateway.contracts import result
from data_gateway.providers import ProviderDescriptor, ProviderRegistry
from data_gateway.provider_contracts import OperationBinding, OperationDefinition


class ProviderVersionTests(unittest.TestCase):
    def test_declared_replacement_does_not_change_existing_binding(self):
        old=Mock(return_value=result('ok',{'version':1}))
        new=Mock(return_value=result('ok',{'version':2}))
        registry=ProviderRegistry()
        registry.register(ProviderDescriptor('old','Old','synthetic','database'),{'read':OperationDefinition(old,'1')})
        binding=registry.bind('old','read','1')
        registry.register(ProviderDescriptor('new','New','synthetic','mcp'),{'read':OperationDefinition(new,'2',replaces=binding)})
        self.assertEqual(registry.execute_binding(binding)['data']['version'],1)
        new.assert_not_called()
        contract=next(p for p in registry.describe() if p['provider_id']=='new')['operation_contracts']['read']
        self.assertEqual(contract['replaces']['provider_id'],'old')
        self.assertFalse(contract['compatibility_verified'])

    def test_wrong_revision_never_dispatches(self):
        handler=Mock(return_value=result('ok'))
        registry=ProviderRegistry()
        registry.register(ProviderDescriptor('fake','Fake','synthetic','mcp'),{'read':OperationDefinition(handler,'2')})
        response=registry.execute_binding(OperationBinding('fake','read','1'))
        self.assertEqual(response['gaps'][0]['reason'],'provider_operation_revision_mismatch')
        self.assertEqual(response['provenance']['source_access']['status'],'not_attempted')
        handler.assert_not_called()

    def test_incremental_registration_does_not_overwrite_and_is_atomic(self):
        registry=ProviderRegistry();handler=Mock(return_value=result('ok'))
        registry.register(ProviderDescriptor('fake','Fake','synthetic','mcp'),{'read':OperationDefinition(handler,'1')})
        registry.register_operation('fake','weather',OperationDefinition(handler,'1'))
        with self.assertRaises(ValueError):registry.register_operation('fake','read',OperationDefinition(handler,'2'))
        self.assertEqual(registry.bind('fake','read','1').revision,'1')
        self.assertEqual(registry.describe()[0]['configured_operations'],['read','weather'])

    def test_legacy_callables_still_work_but_are_not_claimed_versioned(self):
        registry=ProviderRegistry()
        registry.register(ProviderDescriptor('fake','Fake','synthetic','database'),{'read':lambda:result('ok')})
        self.assertEqual(registry.execute('fake','read')['status'],'ok')
        self.assertIsNone(registry.describe()[0]['operation_contracts']['read']['revision'])
        with self.assertRaises(ValueError):registry.bind('fake','read','1')
