import json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from epri_catalog.database.drivers import DamengDriver

class ReadonlyTests(unittest.TestCase):
    def test_native_transaction_is_readonly_before_exposure(self):
        statements=[]
        class Cursor:
            def execute(self,sql):statements.append(sql)
            def close(self):pass
        con=SimpleNamespace(cursor=lambda:Cursor(),rollback=lambda:None,close=lambda:None)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'credentials.json';path.write_text(json.dumps({'server':'test','port':5236,'user':'test','password':'test'}))
            with patch('sys.platform','linux'),patch.dict('sys.modules',{'dmPython':SimpleNamespace(connect=lambda **kwargs:con)}):
                with DamengDriver(path).session():
                    self.assertEqual(statements,['SET TRANSACTION READ ONLY'])

    def test_readonly_setup_failure_closes_connection_and_does_not_yield(self):
        events=[]
        class Cursor:
            def execute(self,sql):raise RuntimeError('unsupported transaction mode')
            def close(self):events.append('cursor_closed')
        con=SimpleNamespace(cursor=lambda:Cursor(),rollback=lambda:events.append('rollback'),close=lambda:events.append('close'))
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'credentials.json';path.write_text(json.dumps({'server':'test','port':5236,'user':'test','password':'test'}))
            with patch('sys.platform','linux'),patch.dict('sys.modules',{'dmPython':SimpleNamespace(connect=lambda **kwargs:con)}):
                with self.assertRaises(RuntimeError):
                    with DamengDriver(path).session():self.fail('Must not expose a writable session')
        self.assertEqual(events,['cursor_closed','rollback','close'])
