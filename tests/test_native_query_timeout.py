import unittest
from data_gateway.database.drivers import DBAPISession
from data_gateway.measurement import SourceError

class NativeTimeoutTests(unittest.TestCase):
    def test_dameng_statement_timeout_is_query_timeout(self):
        class Cursor:
            def execute(self,*args):raise RuntimeError('[CODE:-608] execution timeout')
            def close(self):pass
        class Connection:
            def cursor(self):return Cursor()
        with self.assertRaises(SourceError) as error:DBAPISession(Connection()).read('SELECT COUNT(*) FROM T')
        self.assertEqual(error.exception.reason,'query_timeout')
