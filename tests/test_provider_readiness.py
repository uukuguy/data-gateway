from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from data_gateway.instance_context import InstanceContext
from data_gateway.toolset_management import ToolsetManagement

SOURCE=Path(__file__).resolve().parents[1]/'src/data_gateway/assets/toolsets/defaults/epri_test_measurements.json'
class ProviderReadinessTests(unittest.TestCase):
    def manager(self,mode):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);root=Path(tmp.name)
        p=root/'gateway.json';p.write_text(json.dumps({'measurement':{'mode':mode},'limits':{'cache_path':None},'toolset_sources':[str(SOURCE)]}))
        return ToolsetManagement(InstanceContext.from_file(p),root/'state')
    def test_unconfigured_provider_cannot_go_online(self):
        m=self.manager('disabled');m.set_activation(provider_id='epri-service-bus',enabled=False);before=deepcopy(m.policy)
        with self.assertRaisesRegex(ValueError,'未就绪'):m.set_activation(provider_id='epri-service-bus',enabled=True)
        self.assertEqual(m.policy,before)
    def test_unconfigured_group_and_tool_cannot_open(self):
        m=self.manager('disabled');before=deepcopy(m.policy)
        for target in [{'toolset_id':'epri_test_measurements'},{'tool_name':'discover_measurement_services'}]:
            with self.subTest(target=target),self.assertRaisesRegex(ValueError,'未就绪'):m.set_activation(enabled=True,**target)
            self.assertEqual(m.policy,before)
    def test_configured_can_open_and_downline_preserves_choices(self):
        m=self.manager('dubbo_diagnostic');m.set_activation(toolset_id='epri_test_measurements',enabled=True)
        m.set_activation(provider_id='epri-service-bus',enabled=False)
        self.assertNotIn('discover_measurement_services',m.runtime.published)
        m.set_activation(provider_id='epri-service-bus',enabled=True)
        self.assertIn('discover_measurement_services',m.runtime.published)

    def test_test_source_is_inactive_and_not_published_by_default(self):
        m=self.manager('disabled');group=m.catalog()['toolsets'][0] if hasattr(m,'catalog') else m.runtime.catalog()['toolsets'][0]
        self.assertEqual(group['configuration_status'],'inactive')
        self.assertFalse(group['enabled'])
        self.assertEqual(group['published_tools'],[])
        configured=self.manager('dubbo_diagnostic')
        self.assertNotIn('discover_measurement_services',configured.runtime.published)

if __name__=='__main__':unittest.main()
