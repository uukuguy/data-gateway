import re,subprocess,tempfile,unittest
from pathlib import Path
from starlette.testclient import TestClient
from data_gateway.task_ui import create_task_app
ROOT=Path(__file__).resolve().parents[1]
class ProviderScopedWorkbenchTests(unittest.TestCase):
 def test_source_selection_and_scope_controller(self):
  p=subprocess.run(['node',str(ROOT/'tests/provider_scoped_workbench.cjs')],capture_output=True,text=True)
  self.assertEqual(p.returncode,0,p.stderr)
 def test_home_and_directory_embed_shared_provider_adapter(self):
  with tempfile.TemporaryDirectory() as tmp:
   with TestClient(create_task_app(ROOT/'examples/synthetic/gateway.json',None,Path(tmp)/'runs',Path(tmp)/'presets')) as c:
    home=c.get('/').text;page=c.get('/bus-catalog').text
    self.assertIn('id="summary-provider"',home);self.assertIn('id="directory-provider"',page)
    self.assertIn('class SummaryController',home);self.assertIn('class SummaryController',page)
    self.assertIn('providerView.isActive()',page)
    self.assertIn('id="bus-directory"',page)
    self.assertNotIn('id="provider-directory"',page);self.assertNotIn('national-workspace',page)
    self.assertNotIn('textContent=interfaces',home)
    for text in (home,page):
     for script in re.findall(r'<script[^>]*>(.*?)</script>',text,re.S):
      parsed=subprocess.run(['node','--check','-'],input=script,text=True,capture_output=True)
      self.assertEqual(parsed.returncode,0,parsed.stderr)
