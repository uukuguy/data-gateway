import unittest
from types import SimpleNamespace
from data_gateway.time_defaults import resolve_time_arguments
from test_database_backend import DatabaseBackendTests

class TimeDefaultsTests(unittest.TestCase):
 def setUp(self):
  DatabaseBackendTests.setUp(self)
 def test_explicit_start_is_preserved_and_end_defaults_to_now(self):
  args=resolve_time_arguments(None,'query',{'start_time':'2024-01-01T00:00:00+08:00','end_time':None})
  self.assertEqual(args['start_time'],'2024-01-01T00:00:00+08:00');self.assertIn('+08:00',args['end_time'])
 def test_missing_start_comes_from_records_not_a_fixed_recent_window(self):
  gateway=SimpleNamespace(database=self.backend,catalog=SimpleNamespace(settings=SimpleNamespace(database_series=[SimpleNamespace(id='fixture',table_pattern='OBJECTS',time_column='ID',timezone='Asia/Shanghai')])))
  from unittest.mock import patch
  with patch.object(self.backend.driver,'ordering',return_value="'1998-03-04 12:00:00'"):
   args=resolve_time_arguments(gateway,'query_database_series',{'mapping':'fixture','start_time':None,'end_time':'2026-01-01T00:00:00+08:00'})
  self.assertEqual(args['start_time'],'1998-03-04T12:00:00+08:00')
 def test_real_source_minimum_and_missing_end(self):
  import sqlite3
  with sqlite3.connect(self.path) as db:
   db.executescript("CREATE TABLE TIMES (STAMP TEXT); INSERT INTO TIMES VALUES ('2001-02-03 04:05:06'),('2024-01-01 00:00:00');")
  gateway=SimpleNamespace(database=self.backend,catalog=SimpleNamespace(settings=SimpleNamespace(database_series=[SimpleNamespace(id='fixture',table_pattern='TIMES',time_column='STAMP',timezone='Asia/Shanghai')])))
  args=resolve_time_arguments(gateway,'query_database_series',{'mapping':'fixture','start_time':None,'end_time':None})
  self.assertEqual(args['start_time'],'2001-02-03T04:05:06+08:00')
  self.assertIn('+08:00',args['end_time'])
 def test_date_controls_use_whole_days(self):
  import subprocess
  from pathlib import Path
  p=Path(__file__).resolve().parents[1]/'src/data_gateway/assets/workbench-parameters.js'
  js="const {dateBound}=require(process.argv[1]);if(dateBound('2024-02-29','start_time')!=='2024-02-29T00:00:00+08:00'||dateBound('2024-02-29','end_time')!=='2024-03-01T00:00:00+08:00')process.exit(1);"
  r=subprocess.run(['node','-e',js,str(p)],capture_output=True,text=True);self.assertEqual(r.returncode,0,r.stderr)

class OptionalTimeMCPTests(unittest.TestCase):
 def test_optional_start_resolves_through_mcp_and_preserves_effective_bounds(self):
  import asyncio,tempfile,sys
  from pathlib import Path
  from unittest.mock import patch
  sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
  from build_database_fixture import build
  from data_gateway.service import Gateway
  from data_gateway.server import create_server
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory);build(root/'fixture',profile='small')
   from serve_offline import prepare_synthetic_binding
   prepare_synthetic_binding(root, root/'fixture', state_dir=root/'state')
   gateway=Gateway.from_file(root/'fixture/gateway.json')
   with patch.dict('os.environ',{'DATA_GATEWAY_STATE_DIR':str(root/'state')}):server=create_server(gateway)
   async def run():
    tools={t.name:t for t in await server.list_tools()}
    self.assertNotIn('start_time',tools['query_database_series'].inputSchema.get('required',[]))
    r=await server.call_tool('query_database_series',{'mapping':'synthetic.power','object_id':'SYN000','measurement_id':'P','end_time':'2026-01-02T00:00:00+08:00','source_id':'synthetic.complete'})
    # FastMCP returns content plus structured result.
    payload=r[1] if isinstance(r,tuple) else r.structuredContent
    self.assertNotEqual(payload['status'],'error',payload)
    self.assertEqual(payload['provenance']['effective_time_bounds']['start_time'],'2026-01-01T00:00:00+08:00')
   asyncio.run(run())
