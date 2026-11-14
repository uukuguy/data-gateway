from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from data_gateway.instance_context import InstanceContext
from data_gateway.toolset_management import ToolsetManagement
from test_registration_contract import document

class ProviderLifecycleTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        first=document();second=deepcopy(first);second.update(id='other_group',provider='另一团队');second['metadata']['provider_id']='other';second['tools'][0]['name']='other_read'
        for name,doc in [('first',first),('second',second)]: (self.root/(name+'.json')).write_text(json.dumps(doc))
        path=self.root/'gateway.json';path.write_text(json.dumps({'limits':{'cache_path':None},'toolset_sources':['first.json','second.json']}))
        self.host=InstanceContext.from_file(path);self.state=self.root/'state';self.manager=ToolsetManagement(self.host,self.state)
    def action(self,provider,enabled,stamp):
        with patch('data_gateway.toolset_management.time.time',return_value=stamp):
            self.manager.set_activation(provider_id=provider,enabled=enabled)
    def lifecycle(self,provider):
        group=next(g for g in self.manager.runtime.catalog()['toolsets'] if g['metadata']['provider_id']==provider)
        return group['provider_lifecycle']
    def test_transition_times_order_and_restart(self):
        self.assertEqual(self.lifecycle('team'),{})
        self.action('team',False,1000);self.action('other',False,1001)
        self.assertGreater(self.lifecycle('other')['offline_order'],self.lifecycle('team')['offline_order'])
        self.action('team',True,1002);self.action('other',True,1003)
        self.assertGreater(self.lifecycle('other')['online_order'],self.lifecycle('team')['online_order'])
        self.assertEqual(self.lifecycle('team')['offline_at'],'1970-01-01T00:16:40+00:00')
        before=deepcopy(self.manager.policy)
        self.manager=ToolsetManagement(self.host,self.state)
        self.assertEqual(self.manager.policy,before)
        self.assertEqual(self.lifecycle('other')['online_at'],'1970-01-01T00:16:43+00:00')
    def test_noop_and_toolset_changes_do_not_reorder(self):
        self.action('team',False,1000);self.action('team',True,1001)
        before=deepcopy(self.lifecycle('team'))
        self.action('team',True,1002)
        self.manager.set_activation(toolset_id='contract_team',enabled=False)
        self.assertEqual(self.lifecycle('team'),before)
    def test_alias_and_failed_write_preserve_history(self):
        self.action('数据团队',False,1000)
        self.assertIn('team',self.manager.policy['provider_lifecycle'])
        self.assertNotIn('数据团队',self.manager.policy['provider_lifecycle'])
        before=deepcopy(self.manager.policy)
        with patch.object(self.manager,'_write_active',side_effect=OSError('write failed')):
            with self.assertRaises(OSError):self.action('team',True,1001)
        self.assertEqual(self.manager.policy,before)
    def test_two_stale_management_contexts_keep_global_event_order(self):
        stale=ToolsetManagement(self.host,self.state)
        self.action('team',False,1000)
        with patch('data_gateway.toolset_management.time.time',return_value=1000):
            stale.set_activation(provider_id='other',enabled=False)
        loaded=ToolsetManagement(self.host,self.state).policy['provider_lifecycle']
        self.assertEqual(loaded['team']['offline_at'],loaded['other']['offline_at'])
        self.assertGreater(loaded['other']['offline_order'],loaded['team']['offline_order'])

    def test_new_provider_records_initial_online_event(self):
        new=document();new.update(id='new_group',provider='新团队');new['metadata']['provider_id']='new';new['tools'][0]['name']='new_read'
        with patch('data_gateway.toolset_management.time.time',return_value=2000):self.manager.publish_contract(new)
        self.assertEqual(self.lifecycle('new')['online_at'],'1970-01-01T00:33:20+00:00')
        self.assertNotIn('team',self.manager.policy['provider_lifecycle'])
        before=deepcopy(self.lifecycle('new'));new['description']='更新说明'
        with patch('data_gateway.toolset_management.time.time',return_value=3000):self.manager.publish_contract(new)
        self.assertEqual(self.lifecycle('new'),before)

if __name__=='__main__':unittest.main()
