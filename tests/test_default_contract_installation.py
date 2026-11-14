from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from data_gateway.service import Gateway
from data_gateway.toolset_management import ToolsetManagement
from data_gateway.default_installation import sources

class DefaultContractInstallationTests(unittest.TestCase):
 def test_defaults_are_contract_files_and_update_export_rollback_like_external(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)
   with sqlite3.connect(root/'data.sqlite') as db:db.execute('CREATE TABLE OBJECTS(ID TEXT)')
   p=root/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None},'data_backend':'database','database':{'driver':'sqlite','data_path':'data.sqlite','schemas':['main'],'source_id':'fixture'},'metadata_database':{'driver':'sqlite','metadata_path':'data.sqlite','schemas':['main'],'source_id':'fixture'}}))
   gateway=Gateway.from_file(p)
   self.assertEqual(gateway.catalog.settings.toolset_sources,sources())
   self.assertEqual(len(sources()),23)
   from data_gateway.gateway_contracts import selection_for
   for path in sources():
    doc=json.loads(Path(path).read_text())
    levels={selection_for(tool['name'], provider_id=doc['metadata']['provider_id'])['level'] for tool in doc['tools']}
    self.assertEqual(levels, {next(iter(levels))}, doc['id'])
   manager=ToolsetManagement(gateway,root/'state')
   with self.assertRaisesRegex(ValueError,'不能单独开通或停用'):
    manager.set_activation(toolset_id='table_access',enabled=False)
   self.assertIn('search_data_catalog',manager.runtime.published)
   self.assertNotIn('discover_measurement_services',manager.runtime.published)
   self.assertNotIn('query_source_metadata',manager.runtime.published)
   manager.set_activation(toolset_id='objects',enabled=False)
   self.assertNotIn('find_business_objects',manager.runtime.published)
   self.assertIn('discover_object_catalog',manager.runtime.published)
   manager.set_activation(toolset_id='source_records',enabled=False)
   self.assertNotIn('query_source_records',manager.runtime.published)
   self.assertEqual(len(manager.runtime.tools),sum(len(json.loads(Path(p).read_text())['tools']) for p in sources()))
   document=manager.export_contract(registration_id='default.events')
   self.assertEqual(document['implementation']['factory'],'data_gateway.default_toolsets.events.implementation:load')
   document['tools'][0]['metadata']['limitations'].append('可见范围声明') if document['tools'][0]['metadata'].get('limitations') else document['tools'][0]['metadata'].update(limitations=['可见范围声明'])
   manager.publish_contract(document)
   self.assertEqual(len(manager.runtime.tools),sum(len(json.loads(Path(p).read_text())['tools']) for p in sources()))
   self.assertEqual(manager.export_contract(registration_id='default.events')['tools'][0]['metadata']['limitations'],['可见范围声明'])
   first=manager.history('default.events')[0]['revision']
   manager.rollback('default.events',first)
   self.assertNotIn('limitations',manager.export_contract(registration_id='default.events')['tools'][0]['metadata'])

 def test_remove_one_default_member_does_not_remove_other_sets(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);p=root/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None}}))
   manager=ToolsetManagement(Gateway.from_file(p),root/'state')
   document=manager.export_contract(registration_id='default.events');removed=document['tools'].pop()['name']
   with self.assertRaises(ValueError):manager.publish_contract(document)
   manager.publish_contract(document,allow_removals=True)
   self.assertNotIn(removed,manager.runtime.published)
   self.assertIn('query_object_series',manager.runtime.tools)
   self.assertIn('discover_data_inventory',manager.runtime.published)
   self.assertEqual(len(manager.runtime.tools),sum(len(json.loads(Path(p).read_text())['tools']) for p in sources())-1)

 def test_registration_update_preserves_instance_provider_resources(self):
  from unittest.mock import patch
  from data_gateway.instance_context import InstanceContext
  from test_registration_contract import document
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);p=root/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None}}))
   context=InstanceContext.from_file(p);manager=ToolsetManagement(context,root/'state')
   facade=context.resource('grid-default',lambda:None)
   self.assertIsNotNone(facade)
   marker=object();facade._validation_model_job=marker
   with patch('data_gateway.service.Gateway.__init__',side_effect=AssertionError('provider resources recreated')):
    manager.publish_contract(document())
   self.assertIs(context.resource('grid-default',lambda:None)._validation_model_job,marker)

 def test_loading_event_toolset_does_not_initialize_unrelated_model_service(self):
  import sqlite3
  from unittest.mock import patch
  from data_gateway.instance_context import InstanceContext
  from data_gateway.server import create_server
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)
   with sqlite3.connect(root/'synthetic.db') as connection:connection.execute('CREATE TABLE EXAMPLE(ID TEXT)')
   events=next(path for path in sources() if path.endswith('/events.json'))
   database={'driver':'sqlite','data_path':'synthetic.db','source_id':'fixture','origin':'synthetic','schemas':['main']}
   from tests.binding_fixture import write_saved_binding
   write_saved_binding(root, database)
   p=root/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None},'toolset_sources':[events],
    'data_backend':'database','database':database,
    'network_models':{'cache_path':'models','rules_path':'not-present.json','schema_name':'main'}}))
   with patch('data_gateway.network_models.NetworkModels',side_effect=AssertionError('unrelated model service initialized')):
    with patch.dict('os.environ',{'DATA_GATEWAY_STATE_DIR':str(root/'state')}):
     create_server(InstanceContext.from_file(p))

 def test_renaming_default_tool_keeps_stable_id_and_callable_guidance(self):
  import asyncio
  from data_gateway.instance_context import InstanceContext
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)
   import sqlite3
   with sqlite3.connect(root/'data.sqlite') as db:db.execute('CREATE TABLE OBJECTS(ID TEXT)')
   p=root/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None},'metadata_database':{'driver':'sqlite','metadata_path':'data.sqlite','schemas':['main'],'source_id':'fixture'}}))
   manager=ToolsetManagement(InstanceContext.from_file(p),root/'state')
   doc=manager.export_contract(registration_id='default.object_catalog')
   for tool in doc['tools']:
    if tool['name']=='discover_region_scopes':tool['name']='region_scope_discovery'
   manager.publish_contract(doc)
   response=asyncio.run(manager.runtime.call('region_scope_discovery',{}))
   self.assertFalse(response.isError)
   self.assertEqual(response.structuredContent['provenance']['agent_guidance']['contract']['arguments']['tool_name'],'region_scope_discovery')
   from data_gateway.registered_contracts import RegisteredContracts
   described=RegisteredContracts(manager.runtime,[]).describe(tool_name='list_power_resources')
   candidates=described['input_bindings']['scope']['candidates']
   self.assertIn('region_scope_discovery',[c['tool'] for c in candidates])
   self.assertNotIn('discover_region_scopes',[c['tool'] for c in candidates])

 def test_data_operation_bodies_belong_to_owning_toolset(self):
  self.assertEqual(Gateway.query_distribution_events.__module__,'grid_database.toolsets.events.operations')
  self.assertEqual(Gateway.query_object_series.__module__,'grid_database.toolsets.operation.operations')
  self.assertEqual(Gateway.query_source_records.__module__,'grid_database.toolsets.table_access.operations')
