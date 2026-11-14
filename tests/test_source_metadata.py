import json
from pathlib import Path
import tempfile
import unittest

from data_gateway.service import Gateway


class SourceMetadataTests(unittest.TestCase):
    def fixture(self, root):
        directory=root/'metadata';directory.mkdir()
        (directory/'sg_con_pwrgrid_b.csv').write_bytes(('"ID","NAME","PARENT_ID","NOTE"\r\n'
            "'0101110000','北京电网','0101990101','逗号,和\n换行'\r\n"
            "'0101990000','全国电网',NULL,'NULL'\r\n").encode('gb18030'))
        (directory/'SG_SYS_MEAS_B.csv').write_bytes(('"OBJ_ID","MEAS_ID","NAME_CHN","DESCR","TABLE_NAME_ENG"\r\n'
            "'0101','11012001','电网发电有功','发电有功','SG_CON_PWRGRID_B'\r\n"
            "'0021','11012001','调度口径发电有功功率','另一源定义',NULL\r\n").encode('gb18030'))
        config={'measurement':{'mode':'dubbo_diagnostic'},'limits':{'cache_path':None},
                'source_metadata':{'directory':'metadata','encoding':'gb18030','dialect':'sql_export'},'datasets':[],
                'toolset_sources':['python:data_gateway.grid_toolsets:load'] + [str(Path(__import__('data_gateway').__file__).parent / 'assets/toolsets/examples' / ('legacy_'+name+'.json')) for name in ('source_metadata',)]}
        path=root/'gateway.json';path.write_text(json.dumps(config));return path

    def test_source_tables_rows_and_composite_keys_preserve_source_meaning(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);gateway=Gateway.from_file(self.fixture(root))
            tables=gateway.list_source_tables()
            self.assertEqual(tables['status'],'ok')
            self.assertEqual(len(tables['data']['tables']),2)
            self.assertEqual(tables['provenance']['metadata_origin'],'csv_snapshot')
            table=next(t for t in tables['data']['tables'] if t['table']=='SG_SYS_MEAS_B')
            self.assertIsNone(table['primary_key'])
            self.assertEqual(table['lookup_key_fields'],['OBJ_ID','MEAS_ID'])
            rows=gateway.query_source_metadata('sg_con_pwrgrid_b',query='北京')
            self.assertEqual(rows['data']['rows'][0]['ID'],'0101110000')
            self.assertEqual(rows['data']['rows'][0]['NOTE'],'逗号,和\n换行')
            row=gateway.query_source_metadata('sg_con_pwrgrid_b',filters={'ID':'0101990000'})['data']['rows'][0]
            self.assertIsNone(row['PARENT_ID']);self.assertEqual(row['NOTE'],'NULL')
            all_meas=gateway.query_source_metadata('SG_SYS_MEAS_B',filters={'MEAS_ID':'11012001'},limit=1)
            self.assertEqual(all_meas['data']['total'],2);self.assertEqual(all_meas['data']['next_offset'],1)
            exact=gateway.query_source_metadata('SG_SYS_MEAS_B',filters={'OBJ_ID':'0101','MEAS_ID':'11012001'})
            self.assertEqual(exact['data']['rows'][0]['NAME_CHN'],'电网发电有功')
            self.assertFalse(exact['calculation']['measurement_availability_verified'])
            with self.assertRaises(ValueError):gateway.query_source_metadata('../outside')
            with self.assertRaises(ValueError):gateway.query_source_metadata('SG_SYS_MEAS_B',filters={'unknown':'x'})


    def test_duplicate_keys_and_unterminated_export_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=self.fixture(root)
            data=root/'metadata'/'SG_SYS_MEAS_B.csv';text=data.read_bytes().decode('gb18030');data.write_bytes((text+text.splitlines()[1]+'\n').encode('gb18030'))
            with self.assertRaises(ValueError):Gateway.from_file(path).list_source_tables()
        from data_gateway.source_metadata import sql_export_rows
        with self.assertRaises(ValueError):list(sql_export_rows("'unterminated"))
        self.assertEqual(list(sql_export_rows("'a''b',NULL,'NULL',0001\n")),[["a'b",None,'NULL','0001']])

    def test_real_mcp_exposes_source_metadata_and_exact_key_queries(self):
        import asyncio
        from data_gateway.client import connect
        async def execute(path):
            async with connect(path) as session:
                listed=await session.list_tools()
                self.assertIn('query_source_metadata',[t.name for t in listed.tools])
                tables=await session.call_tool('list_source_tables',{})
                self.assertEqual(tables.structuredContent['data']['tables'][0]['row_count'],2)
                found=await session.call_tool('query_source_metadata',{'table':'sg_con_pwrgrid_b','filters':{'ID':'0101110000'}})
                self.assertEqual(found.structuredContent['data']['rows'][0]['NAME'],'北京电网')
        with tempfile.TemporaryDirectory() as directory:
            asyncio.run(execute(self.fixture(Path(directory))))




    def test_snapshot_refresh_rejects_bad_batch_without_replacing_valid_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=self.fixture(root);gateway=Gateway.from_file(path)
            before=gateway.list_source_tables()['provenance']['metadata_snapshot']
            file=root/'metadata'/'sg_con_pwrgrid_b.csv';original=file.read_bytes()
            file.write_bytes(original+b"'broken'\n")
            with self.assertRaises(ValueError):gateway.list_source_tables(refresh=True)
            self.assertEqual(gateway.list_source_tables()['provenance']['metadata_snapshot'],before)
            self.assertEqual(gateway.query_source_metadata('sg_con_pwrgrid_b',filters={'ID':'0101110000'})['data']['rows'][0]['NAME'],'北京电网')
            file.write_bytes(original.replace('北京电网'.encode('gb18030'),'源侧新名称'.encode('gb18030')))
            after=gateway.list_source_tables(refresh=True)['provenance']['metadata_snapshot']
            self.assertNotEqual(after,before)
            self.assertEqual(gateway.query_source_metadata('sg_con_pwrgrid_b',filters={'ID':'0101110000'})['data']['rows'][0]['NAME'],'源侧新名称')
