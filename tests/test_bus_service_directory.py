import tempfile,unittest
from pathlib import Path
from epri_service_bus.model_sources import ModelSources
from epri_service_bus.service_directory import ServiceDirectory,TABLE
from epri_service_bus.measurement import SourceError
class ServicesTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.calls=[];self.raw=b'dcloud.model.common.ConModel\r\ndcloud.model.dev.DistributeDevModel\r\ndubbo>'
  owner=self
  class Transport:
   def _exchange(self,command,timeout=None):owner.calls.append((command,timeout));return owner.raw
  self.models=ModelSources({'prod':{'origin':'production','host':'source.invalid','tables':{'GRID':{'service':'dcloud.model.common.ConModel','columns':['ID','NAME']}}}},Path(self.tmp.name),lambda c:Transport());self.directory=ServiceDirectory(self.models)
 def test_one_source_snapshot_is_paged_locally_and_binding_is_not_enablement(self):
  first=self.directory.refresh('prod',TABLE,page_size=1,max_pages=1);self.assertFalse(first['complete']);self.assertEqual(len(self.calls),1)
  second=self.directory.refresh('prod',TABLE,page_size=1,max_pages=1);self.assertTrue(second['complete']);self.assertEqual(len(self.calls),1)
  found=self.directory.search('prod',limit=20);self.assertEqual(found['total'],2);self.assertEqual(found['objects'][0]['attributes']['INTERFACE'],'dcloud.model.common.ConModel')
  self.assertTrue(found['objects'][0]['configured']);self.assertFalse(found['objects'][1]['configured']);self.assertIsNone(found['objects'][1]['provider_enabled_verified']);self.assertEqual(self.calls[0][0],b'ls\r\n');self.assertLessEqual(self.calls[0][1],5)
 def test_invalid_reply_is_not_successful_empty_inventory(self):
  self.raw=b'Failed to list services\ndubbo>'
  with self.assertRaises(SourceError):self.directory.refresh('prod',TABLE)
 def test_missing_checkpoint_is_not_automatically_requeried(self):
  self.directory.refresh('prod',TABLE,page_size=1,max_pages=1);self.directory.snapshot_path('prod').unlink()
  with self.assertRaises(SourceError):self.directory.refresh('prod',TABLE,page_size=1,max_pages=1)
  self.assertEqual(len(self.calls),1)

 def test_presentation_exclusions_filter_rows_and_counts_without_source_calls(self):
  from types import SimpleNamespace
  from epri_service_bus.catalog_sync import CatalogSync
  self.directory.refresh('prod',TABLE,page_size=50,max_pages=1)
  hidden=['dcloud.model.dev.DistributeDevModel'];before=len(self.calls)
  found=self.directory.search('prod',excluded=hidden);self.assertEqual(found['total'],1)
  self.assertNotIn(hidden[0],str(found['objects']));self.assertEqual(self.directory.search('prod')['total'],2)
  sync=CatalogSync(self.models,Path(self.tmp.name)/'sync',directory=SimpleNamespace(definitions={}),services=self.directory)
  sync.configure('prod',{'excluded_services':hidden});status=sync.status('prod')
  self.assertEqual(status['discovered_service_count'],1);self.assertEqual(status['targets'][0]['display_count'],1)
  self.assertEqual(len(self.calls),before)

 def test_unbuilt_directory_is_unknown_count_with_configured_services_preserved(self):
  from types import SimpleNamespace
  from epri_service_bus.catalog_sync import CatalogSync
  sync=CatalogSync(self.models,Path(self.tmp.name)/'sync',directory=SimpleNamespace(definitions={}),services=self.directory)
  status=sync.status('prod')
  self.assertIsNone(status['discovered_service_count'])
  self.assertEqual(status['configured_service_count'],1)
  self.assertEqual(status['configured_service_names']['dcloud.model.common.ConModel'],'电力容器模型')
  self.assertEqual(status['connectivity']['state'],'not_checked')
  self.assertEqual(status['service_catalog']['state'],'unbuilt')
  self.assertEqual(self.calls,[])

 def test_failed_refresh_preserves_existing_service_inventory(self):
  from types import SimpleNamespace
  from epri_service_bus.catalog_sync import CatalogSync
  self.directory.refresh('prod',TABLE,page_size=50,max_pages=1)
  self.raw=b'Failed to list services\ndubbo>'
  with self.assertRaises(SourceError):self.directory.refresh('prod',TABLE,page_size=50,max_pages=1,reset=True)
  sync=CatalogSync(self.models,Path(self.tmp.name)/'sync',directory=SimpleNamespace(definitions={}),services=self.directory)
  status=sync.status('prod')
  self.assertEqual(status['discovered_service_count'],2)
  self.assertEqual(len(status['services']),2)
