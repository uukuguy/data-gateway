import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from data_gateway.instance_context import InstanceContext
from data_gateway.server import create_server

class InstanceDataSourceTests(unittest.TestCase):
 def test_zero_tool_instance_does_not_construct_database_adapters(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None},'toolset_sources':[],
    'data_environment':'historical','data_backend':'database','database':{'driver':'dameng','source_id':'unopened','schemas':['EXAMPLE'],'credentials_file':'must-not-be-read.json'}}))
   with patch('data_gateway.database.factory.create_backend',side_effect=AssertionError('source adapter loaded')):
    with patch.dict('os.environ',{'DATA_GATEWAY_STATE_DIR':str(Path(d)/'state')}):
     gateway=InstanceContext.from_file(p);create_server(gateway)
    self.assertEqual(gateway.data_sources.describe()[0]['connection_verified'],False)
