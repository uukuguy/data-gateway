import unittest
from types import SimpleNamespace
from data_gateway.provider_background import tick_once
class MaintenanceTests(unittest.TestCase):
 def test_offline_provider_never_runs_and_runtime_changes_are_observed(self):
  calls=[];resource=SimpleNamespace(background_tick=lambda can_access:calls.append(can_access()))
  host=SimpleNamespace(_resources={'bus':resource});runtime=SimpleNamespace(suspended_providers={'bus'})
  tick_once(host,lambda:runtime);self.assertEqual(calls,[])
  runtime.suspended_providers.clear();tick_once(host,lambda:runtime);self.assertEqual(calls,[True])
 def test_source_access_gate_changes_during_a_step(self):
  runtime=SimpleNamespace(suspended_providers=set());observed=[]
  def run(can_access):
   observed.append(can_access());runtime.suspended_providers.add('bus');observed.append(can_access())
  tick_once(SimpleNamespace(_resources={'bus':SimpleNamespace(background_tick=run)}),lambda:runtime)
  self.assertEqual(observed,[True,False])
