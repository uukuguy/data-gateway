import json
from pathlib import Path
import tempfile
import unittest
from copy import deepcopy

from data_gateway.service import Gateway
from data_gateway.toolset_management import ToolsetManagement
from test_registration_contract import document

class ContractUpdateTests(unittest.TestCase):
 def setUp(self):
  temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
  self.root=Path(temp.name);p=self.root/'gateway.json'
  p.write_text(json.dumps({'limits':{'cache_path':None},'toolset_sources':[]}))
  self.gateway=Gateway.from_file(p);self.manager=ToolsetManagement(self.gateway,self.root/'state')
  self.doc=document();self.doc['registration_id']='team.contract'

 def test_idempotent_update_diff_export_and_restart(self):
  first=self.manager.publish_contract(self.doc)
  self.assertIs(first,self.manager.publish_contract(deepcopy(self.doc)))
  updated=deepcopy(self.doc);updated['tools'][0]['description']='修订的含义'
  self.assertEqual(self.manager.preview(updated)['modified'],['contract_read'])
  self.manager.publish_contract(updated)
  exported=self.manager.export_contract(registration_id='team.contract')
  self.assertEqual(exported['tools'][0]['description'],'修订的含义')
  restarted=ToolsetManagement(self.gateway,self.root/'state')
  self.assertEqual(restarted.export_contract(registration_id='team.contract'),exported)

 def test_removal_requires_confirmation_and_rollback_restores(self):
  self.manager.publish_contract(self.doc)
  revision=self.manager.history('team.contract')[-1]['revision']
  empty=deepcopy(self.doc);empty['tools']=[]
  self.assertEqual(self.manager.preview(empty)['removed'],['contract_read'])
  with self.assertRaisesRegex(ValueError,'remov'):self.manager.publish_contract(empty)
  self.assertIn('contract_read',self.manager.runtime.published)
  self.manager.publish_contract(empty,allow_removals=True)
  self.assertNotIn('contract_read',self.manager.runtime.published)
  self.manager.rollback('team.contract',revision,allow_removals=True)
  self.assertIn('contract_read',self.manager.runtime.published)

 def test_partial_export_does_not_remove_other_owned_tools(self):
  second=deepcopy(self.doc['tools'][0]);second['name']='contract_other';self.doc['tools'].append(second)
  self.manager.publish_contract(self.doc)
  selected=self.manager.export_contract(tool_name='contract_read')
  self.assertEqual(selected['scope'],'partial')
  selected['tools'][0]['description']='修改选中工具'
  self.manager.publish_contract(selected)
  self.assertEqual(self.manager.runtime.published,{'contract_read','contract_other'})

 def test_other_registration_name_collision_is_rejected(self):
  self.manager.publish_contract(self.doc)
  foreign=deepcopy(self.doc);foreign['registration_id']='another.owner';foreign['id']='another_set'
  with self.assertRaises(ValueError):self.manager.publish_contract(foreign)
  self.assertEqual(len(self.manager.entries),1)

 def test_instance_activation_is_persistent_and_not_exported_as_provider_definition(self):
  self.manager.publish_contract(self.doc)
  self.manager.set_activation(toolset_id='contract_team',enabled=False)
  self.assertNotIn('contract_read',self.manager.runtime.published)
  self.assertEqual(self.manager.export_contract(registration_id='team.contract')['tools'][0]['name'],'contract_read')
  restarted=ToolsetManagement(self.gateway,self.root/'state')
  self.assertNotIn('contract_read',restarted.runtime.published)
  restarted.set_activation(toolset_id='contract_team',enabled=True)
  self.assertIn('contract_read',restarted.runtime.published)

 def test_bundle_is_atomic_and_keeps_independent_ownership(self):
  one=deepcopy(self.doc);two=deepcopy(self.doc)
  two['registration_id']='another.registration';two['id']='another_group';two['tools'][0]['name']='another_read'
  self.manager.publish_contract({'contract_version':1,'registrations':[one,two]})
  exported=self.manager.export_contract(toolset_id='contract_team')
  self.assertEqual(exported['registration_id'],'team.contract')
  broken=deepcopy(two);broken['tools'][0]['name']='contract_read'
  with self.assertRaises(ValueError):self.manager.publish_contract({'contract_version':1,'registrations':[one,broken]})
  self.assertEqual(self.manager.runtime.published,{'contract_read','another_read'})

 def test_existing_preview_cannot_overwrite_newer_publication(self):
  self.manager.publish_contract(self.doc);old=self.manager.preview(self.doc)['generation']
  changed=deepcopy(self.doc);changed['version']='2';self.manager.publish_contract(changed)
  with self.assertRaisesRegex(ValueError,'preview again'):
   self.manager.publish_contract(self.doc,expected_generation=old)

 def test_explicit_tool_id_survives_public_name_change(self):
  self.doc['tools'][0]['id']='team.stable_read';self.manager.publish_contract(self.doc)
  changed=deepcopy(self.doc);changed['tools'][0]['name']='renamed_read'
  preview=self.manager.preview(changed)
  self.assertEqual(preview['removed'],[])
  self.assertEqual(preview['modified'],['renamed_read'])
  self.manager.publish_contract(changed)
  self.assertEqual(self.manager.export_contract(tool_name='renamed_read')['tools'][0]['id'],'team.stable_read')

 def test_stored_revision_checksum_is_verified(self):
  self.manager.publish_contract(self.doc)
  entry=self.manager.entries[0];path=Path(entry['path']);tampered=json.loads(path.read_text());tampered['version']='tampered';path.write_text(json.dumps(tampered))
  with self.assertRaisesRegex(ValueError,'checksum'):
   ToolsetManagement(self.gateway,self.root/'state')
  with self.assertRaisesRegex(ValueError,'checksum'):
   self.manager.revision_document('team.contract',entry['revision'])
