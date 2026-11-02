import asyncio
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from data_gateway.service import Gateway
from data_gateway.server import create_server

class DatabaseGatewayTests(unittest.TestCase):
    def test_database_mode_uses_database_for_metadata_and_mcp_records(self):
        with tempfile.TemporaryDirectory()as tmp:
            root=Path(tmp)
            with sqlite3.connect(root/'db.sqlite')as c:
                c.execute('CREATE TABLE OBJECTS (ID TEXT PRIMARY KEY, NAME TEXT)')
                c.execute('INSERT INTO OBJECTS VALUES (?,?)',('001','北京电网'))
            config={'data_backend':'database','database':{'driver':'sqlite','data_path':'db.sqlite','schemas':['main'],'source_id':'fixture'},'source_metadata':{'directory':'missing-csv'},'limits':{'cache_path':None}}
            path=root/'config.json';path.write_text(json.dumps(config))
            gateway=Gateway.from_file(path)
            response=gateway.query_source_records('OBJECTS',columns=['ID','NAME'],filters={'ID':'001'})
            self.assertEqual(response['data']['rows'][0]['NAME'],'北京电网')
            self.assertEqual(response['provenance']['metadata_origin'],'database:sqlite')
            self.assertEqual(gateway.query_source_metadata('OBJECTS',filters={'ID':'001'})['status'],'unavailable')
            self.assertEqual(gateway.describe_source_table('OBJECTS')['data']['primary_key'],['ID'])
            self.assertEqual(gateway.query_source_records('OBJECTS',columns=['ID'])['data']['rows'],[{'ID':'001'}])
            self.assertEqual(gateway.discover_data_capabilities()['data']['data_backend'],'database')
            async def invoke():
                server=create_server(gateway);tools=await server.list_tools()
                self.assertIn('query_source_records',[x.name for x in tools]);self.assertIn('describe_source_table',[x.name for x in tools])
                return await server.call_tool('query_source_records',{'table':'main.OBJECTS','filters':{'ID':'001'}})
            result=asyncio.run(invoke());self.assertIsNotNone(result)

    def test_service_bus_metadata_does_not_read_the_database(self):
        with tempfile.TemporaryDirectory()as tmp:
            root=Path(tmp)
            with sqlite3.connect(root/'meta.sqlite')as c:c.execute('CREATE TABLE DICT (CODE TEXT PRIMARY KEY, NAME TEXT)');c.execute("INSERT INTO DICT VALUES ('1','频率')")
            config={'metadata_database':{'driver':'sqlite','metadata_path':'meta.sqlite','schemas':['main'],'source_id':'meta'},'limits':{'cache_path':None}}
            path=root/'config.json';path.write_text(json.dumps(config));gateway=Gateway.from_file(path)
            self.assertEqual(gateway.query_source_metadata('DICT')['status'],'unavailable')
            self.assertEqual(gateway.describe_source_table('DICT')['data']['primary_key'],['CODE'])
            self.assertIsNone(gateway.database)
            self.assertEqual(gateway.discover_data_capabilities()['data']['data_backend'],'service_bus')
