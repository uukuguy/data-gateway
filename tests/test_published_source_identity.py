import unittest
from types import SimpleNamespace as NS
from data_gateway.contracts import Settings
from data_gateway.instance_identity import data_source_label

def runtime(entries):
 tools={};groups=[]
 for name,label,environment in entries:
  tools[name]=NS(provider_metadata={'provider_id':name,'data_environment':environment},definition=NS(execution=NS(environment_id=None)))
  groups.append({'provider':label,'metadata':{'provider_id':name,'data_environment':environment},'published_tools':[name]})
 return NS(published=set(tools),tools=tools,environment_id='historical',catalog=lambda:{'toolsets':groups})

class PublishedIdentityTests(unittest.TestCase):
 def test_live_provider_label_does_not_inherit_unused_database_backend(self):
  settings=Settings(data_backend='database',data_environment='historical',database={'driver':'dameng','origin':'source','source_id':'dm','schemas':['SG'],'credentials_file':'unused'})
  r=runtime([('national','国调总线 · 电科院','live_production')]);self.assertEqual(data_source_label(settings,r),{'label':'国调总线 · 电科院'})
 def test_mixed_provider_environments_remain_provider_scoped(self):
  from data_gateway.instance_identity import published_data_environment
  r=runtime([('national','国调','live_production'),('intranet','内网','historical_copy')]);self.assertEqual(published_data_environment(r),'provider_scoped')
  r.published={'national'};self.assertEqual(published_data_environment(r),'live_production');self.assertEqual(data_source_label(Settings(),r),{'label':'国调'})
