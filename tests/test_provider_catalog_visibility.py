import json
from pathlib import Path
import tempfile
import unittest
from data_gateway.instance_context import InstanceContext
from data_gateway.toolset_runtime import ToolsetRuntime

GROUPS=['epri_structured_query','epri_advanced_exploration','epri_test_measurements','epri_service_discovery','epri_measurement_data','epri_measurement_statistics','epri_measurement_events','epri_measurement_similarity','epri_measurement_quality']

class ProviderCatalogVisibilityTests(unittest.TestCase):
    def test_offline_provider_keeps_all_registered_groups_without_connection(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'gateway.json'
            path.write_text(json.dumps({'limits':{'cache_path':None},'measurement':{'mode':'disabled'}}))
            host=InstanceContext.from_file(path)
            policy={'toolsets':dict.fromkeys(GROUPS,True),'providers':{'epri-service-bus':False}}
            runtime=ToolsetRuntime(host,managed_policy=policy)
            catalog=runtime.catalog()
            groups=[g for g in catalog['toolsets'] if g.get('metadata',{}).get('provider_id')=='epri-service-bus']
            self.assertEqual({g['id'] for g in groups},set(GROUPS))
            self.assertEqual(sum(len(g['tools']) for g in groups),47)
            self.assertTrue(all(g['provider_enabled'] is False for g in groups))
            self.assertTrue(all(not g['published_tools'] for g in groups))
            self.assertNotIn('derive_measurements',runtime.published)
            self.assertNotIn('query_measurement_history',catalog['configured_tools'])
            self.assertEqual(host.catalog.settings.measurement.mode,'disabled')

    def test_all_activation_combinations_keep_registered_toolsets_visible(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'gateway.json'
            path.write_text(json.dumps({'limits':{'cache_path':None},'measurement':{'mode':'disabled'}}))
            host=InstanceContext.from_file(path)
            for provider_on in (False,True):
                for opened in (False,True):
                    with self.subTest(provider_on=provider_on,opened=opened):
                        runtime=ToolsetRuntime(host,managed_policy={'toolsets':dict.fromkeys(GROUPS,opened),'providers':{'epri-service-bus':provider_on}})
                        groups=[g for g in runtime.catalog()['toolsets'] if g.get('metadata',{}).get('provider_id')=='epri-service-bus']
                        self.assertEqual({g['id'] for g in groups},set(GROUPS))
                        self.assertTrue(all(g['provider_enabled']==provider_on for g in groups))
                        self.assertTrue(all(g['configuration_status']==('inactive' if g['id']=='epri_test_measurements' else 'not_configured') for g in groups))
                        self.assertFalse(any(g['published_tools'] for g in groups))

    def test_provider_roundtrip_preserves_group_choices_and_publication(self):
        from data_gateway.toolset_management import ToolsetManagement
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'gateway.json'
            path.write_text(json.dumps({'limits':{'cache_path':None},'measurement':{'mode':'dubbo_diagnostic'}}))
            manager=ToolsetManagement(InstanceContext.from_file(path),Path(folder)/'state')
            manager.set_activation(toolset_id='epri_measurement_data',enabled=True)
            manager.set_activation(toolset_id='epri_test_measurements',enabled=True)
            manager.set_activation(toolset_id='epri_measurement_quality',enabled=False)
            def groups():
                return {g['id']:g for g in manager.runtime.catalog()['toolsets'] if g.get('metadata',{}).get('provider_id')=='epri-service-bus'}
            before=groups()
            self.assertIn('derive_measurements',manager.runtime.tools)
            self.assertIn('fetch_measurements',manager.runtime.published)
            manager.set_activation(provider_id='epri-service-bus',enabled=False)
            offline=groups()
            self.assertEqual(set(offline),set(GROUPS))
            self.assertTrue(offline['epri_measurement_data']['enabled'])
            self.assertFalse(offline['epri_measurement_quality']['enabled'])
            self.assertTrue(all(not g['published_tools'] for g in offline.values()))
            manager.set_activation(provider_id='epri-service-bus',enabled=True)
            online=groups()
            self.assertEqual({k:g['enabled'] for k,g in before.items()},{k:g['enabled'] for k,g in online.items()})
            self.assertIn('fetch_measurements',manager.runtime.published)
            self.assertNotIn('assess_measurement_quality',manager.runtime.published)

if __name__=='__main__':unittest.main()
