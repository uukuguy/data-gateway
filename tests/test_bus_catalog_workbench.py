import json,os,re,tempfile,unittest,subprocess
from pathlib import Path
from unittest.mock import patch
from starlette.testclient import TestClient
from data_gateway.instance_context import InstanceContext
from data_gateway.server import create_server,BearerMiddleware
from data_gateway.task_ui import create_task_app
ROOT=Path(__file__).resolve().parents[1]
class CatalogWorkbenchTests(unittest.TestCase):
 def test_separate_catalog_page_and_home_summary(self):
  with tempfile.TemporaryDirectory() as d:
   app=create_task_app(ROOT/'examples/synthetic/gateway.json',None,Path(d)/'runs',Path(d)/'presets')
   with TestClient(app) as c:
    home=c.get('/').text;page=c.get('/bus-catalog')
    self.assertEqual(page.status_code,200);self.assertIn('href="/bus-catalog"',home);self.assertNotIn('id="bus-catalog-summary"',home);self.assertIn('id="catalog-alignment"',page.text);self.assertIn('summary-provider',home);self.assertIn('WorkbenchProviderData.mountHome',home)
    self.assertIn('本表关联目录',page.text);self.assertIn('业务数据查询',page.text);self.assertIn('id="relation-scope"',page.text);self.assertIn('id="relation-back"',page.text);self.assertIn('id="detail-back"',page.text);self.assertIn('function returnDirectory()',page.text);self.assertIn('id="table-query"',page.text);self.assertNotIn('table_policy_allowed',page.text);self.assertNotIn('allowed_tables',page.text);self.assertIn('id="query-total"',page.text);self.assertIn('id="query-page-size"',page.text);self.assertIn('id="query-columns-panel"',page.text);self.assertIn('id="query-field-search"',page.text);self.assertIn('收起查询',page.text);self.assertNotIn("document.querySelector('.directory-workspace').hidden=true",page.text);self.assertIn('id="query-run"',page.text);self.assertNotIn('id="query-prepare"',page.text);self.assertNotIn('id="query-execute"',page.text);self.assertNotIn('data-query-record',page.text);self.assertIn('record.attributes.TABLE_NAME_CHN||record.name||ctx.table',page.text);self.assertIn('execute_bus_query',page.text);self.assertIn('read_measurement_result',page.text);self.assertIn('id="service-list"',page.text);self.assertIn('id="directory-records"',page.text);self.assertIn('id="record-detail"',page.text);self.assertIn('id="maintenance-dialog"',page.text);self.assertLess(page.text.index('id="browse-heading"'),page.text.index('id="sync-heading"'))
    for word in ['对象类型','表目录','字段定义','指标定义','周期与预算设置','目录浏览']:self.assertIn(word,page.text)
    self.assertIn('aria-current="page" href="/bus-catalog"',page.text)
    self.assertIn('<span id="breadcrumb">服务总线目录</span>',page.text)
    self.assertIn('<span id="breadcrumb">网关能力总览</span>',home)
    self.assertNotIn('业务语义目录',home)
    self.assertNotIn('已保存验证案例',home)
    self.assertNotIn('id="case-count"',home)
    self.assertIn('id="home-bus-count"',home)
    self.assertIn('id="home-directory-count"',home)
    self.assertIn('id="home-object-count"',home)
    self.assertIn('<span id="breadcrumb">接入服务管理</span>',c.get('/mcp-services').text)
    self.assertIn('<span id="breadcrumb">调用任务诊断</span>',c.get('/diagnostics').text)
 def test_navigation_labels_have_consistent_six_character_length(self):
  text=(ROOT/'src/data_gateway/assets/workbench.html').read_text().split('</aside>')[0]
  labels=re.findall(r'class="nav-item[^>]*>.*?</span>([^<]+)</(?:a|button)>',text)
  self.assertEqual(labels,['网关能力总览','服务总线目录','数据库目录','工具调用验证','历史验证记录','网关运行监视','调用任务诊断','接入服务管理','网关使用指引'])
  self.assertEqual({len(x) for x in labels if x != '数据库目录'}, {6})
  self.assertEqual(len('数据库目录'), 5)
 def test_page_script_parses(self):
  text=(ROOT/'src/data_gateway/assets/bus-catalog.html').read_text();js=re.search(r'<script>(.*?)</script>',text,re.S)[1]
  result=subprocess.run(['node','--check','-'],input=js,text=True,capture_output=True);self.assertEqual(result.returncode,0,result.stderr)
 def test_management_is_authorized_and_operations_are_closed(self):
  from data_gateway.contracts import Settings
  if 'service_bus_models' not in Settings.model_fields:
   self.skipTest('bus provider admin is not on this branch')
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);config=root/'gateway.json';config.write_text(json.dumps({'limits':{'cache_path':None},'toolset_sources':[],'data_environment':'synthetic','service_bus_models':{'prod':{'origin':'production','host':'source.invalid','tables':{'MODEL':{'service':'dcloud.model.common.ConModel','columns':['ID','NAME']}}}}}))
   with patch.dict(os.environ,{'DATA_GATEWAY_STATE_DIR':str(root/'state')}):
    host=InstanceContext.from_file(config)
    from epri_service_bus.investigation import Investigation
    host.resource('epri-service-bus',lambda:Investigation(host));server=create_server(host)
    with TestClient(BearerMiddleware(server.streamable_http_app(),'reader','owner')) as c:
     request={'action':'provider_data','provider_id':'epri-service-bus','operation':'status','arguments':{}}
     self.assertEqual(c.post('/admin/toolsets',json=request,headers={'Authorization':'Bearer reader'}).status_code,401)
     headers={'Authorization':'Bearer owner'};response=c.post('/admin/toolsets',json=request,headers=headers);self.assertEqual(response.status_code,200);self.assertEqual(response.json()['sources'][0]['source_id'],'prod')
     self.assertEqual(c.post('/admin/toolsets',json=request,headers={**headers,'Origin':'https://untrusted.test'}).status_code,403)
     server.toolset_runtime.suspended_providers.add('epri-service-bus')
     paused={**request,'operation':'sync','arguments':{'source':'prod','target':'model:MODEL'}}
     self.assertEqual(c.post('/admin/toolsets',json=paused,headers=headers).status_code,400)
     self.assertFalse(c.post('/admin/toolsets',json=request,headers=headers).json()['provider_enabled'])
     request['operation']='execute_sql';self.assertEqual(c.post('/admin/toolsets',json=request,headers=headers).status_code,400)
     request.update(operation='configure',arguments={'source':'prod','policy':{'max_pages_per_tick':100}});self.assertEqual(c.post('/admin/toolsets',json=request,headers=headers).status_code,400)
