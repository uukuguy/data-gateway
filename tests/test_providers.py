import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock


class ProviderTests(unittest.TestCase):
    def test_explicit_dispatch_never_falls_back_or_calls_unsupported_operation(self):
        from data_gateway.providers import ProviderDescriptor, ProviderRegistry
        from data_gateway.contracts import result
        first=Mock(return_value=result('ok',{'value':1}))
        second=Mock(return_value=result('ok',{'value':2}))
        registry=ProviderRegistry()
        registry.register(ProviderDescriptor('team-a','Team A','external','mcp'),{'load.query':first})
        registry.register(ProviderDescriptor('team-b','Team B','external','service_bus'),{'load.query':second})
        self.assertEqual(registry.execute('team-b','load.query',object_id='same')['data']['value'],2)
        second.assert_called_once_with(object_id='same');first.assert_not_called()
        self.assertEqual(registry.execute('team-a','weather.query')['gaps'][0]['reason'],'source_capability_not_configured')
        self.assertEqual(registry.execute('missing','load.query')['gaps'][0]['reason'],'provider_not_registered')
        first.assert_not_called()
        with self.assertRaises(ValueError):registry.register(ProviderDescriptor('team-a','Other','external','mcp'),{})

    def test_sqlite_records_preserve_payload_and_report_provider_without_touching_source(self):
        from data_gateway.service import Gateway
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with sqlite3.connect(root/'data.sqlite') as db:
                db.execute('CREATE TABLE objects(ID TEXT PRIMARY KEY,VALUE REAL)')
                db.execute('INSERT INTO objects VALUES(?,?)',('001',12.5))
            config={'data_backend':'database','database':{'driver':'sqlite','data_path':'data.sqlite','source_id':'fictional-fixture','origin':'synthetic','schemas':['main']},'limits':{'cache_path':None}}
            (root/'gateway.json').write_text(json.dumps(config));g=Gateway.from_file(root/'gateway.json')
            r=g.query_source_records('main.objects',columns=['ID','VALUE'])
            self.assertEqual(r['status'],'ok');self.assertEqual(r['data']['rows'],[{'ID':'001','VALUE':12.5}])
            self.assertEqual(r['provenance']['provider']['kind'],'synthetic')
            self.assertEqual(r['provenance']['provider']['channel'],'database')
            self.assertEqual(r['provenance']['provider']['driver'],'sqlite')
            caps=g.discover_data_capabilities()['data']['providers']
            self.assertEqual(len(caps),1);self.assertEqual(caps[0]['configured_operations'],['records.query'])
            self.assertFalse(caps[0]['live_data_verified'])
            self.assertFalse(caps[0]['operation_inventory_complete'])
            from data_gateway.measurement import SourceError
            with unittest.mock.patch.object(g.database,'query_records',side_effect=SourceError('source_connection_error','unreachable')):
                failed=g.query_source_records('main.objects')
            self.assertEqual(failed['status'],'error')
            self.assertEqual(failed['gaps'][0]['reason'],'source_connection_error')
            self.assertEqual(failed['provenance']['provider']['provider_id'],'database.primary')

    def test_dameng_registration_does_not_read_credentials_or_connect(self):
        from data_gateway.service import Gateway
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/'gateway.json';p.write_text(json.dumps({'data_backend':'database','database':{'driver':'dameng','credentials_file':'absent.json','source_id':'internal-source','schemas':['SG_DATACENTER']},'limits':{'cache_path':None}}))
            g=Gateway.from_file(p)
            with unittest.mock.patch.object(g.database,'_catalog',side_effect=AssertionError('must not probe')):
                provider=g.discover_data_capabilities()['data']['providers'][0]
            self.assertEqual(provider['kind'],'dameng');self.assertEqual(provider['source_id'],'internal-source')

    def test_provider_span_keeps_task_chain_without_logging_payload(self):
        from data_gateway.providers import ProviderDescriptor, ProviderRegistry
        from data_gateway.diagnostics import Diagnostics
        from data_gateway.contracts import result
        with tempfile.TemporaryDirectory() as d:
            sink=Diagnostics(Path(d)/'calls.jsonl');registry=ProviderRegistry()
            registry.register(ProviderDescriptor('test','Test','synthetic','database'),
                              {'records.query':lambda **kwargs:result('partial',{'secret':'do-not-log'})})
            with sink.call('query_source_records',{'task_id':'provider-test'}) as trace:
                response=registry.execute('test','records.query',table='private-table')
                sink.finish(trace,response['status'])
            sink.close();text=(Path(d)/'calls.jsonl').read_text()
            rows=[json.loads(line) for line in text.splitlines()]
            child=[row for row in rows if row.get('stage')=='provider.execute']
            self.assertEqual(len(child),2)
            self.assertEqual(child[0]['parent_span_id'],trace['span_id'])
            self.assertEqual(child[-1]['result_status'],'partial')
            self.assertNotIn('do-not-log',text);self.assertNotIn('private-table',text)
