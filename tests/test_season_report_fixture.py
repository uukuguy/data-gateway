import json
from pathlib import Path
import sys,tempfile,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
class SeasonFixtureTests(unittest.TestCase):
    def test_hourly_source_has_disjoint_month_boundary_pages(self):
        from fixtures.season_report_bus import build, Transport
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);build(root)
            t=Transport(root)
            sql="SELECT ID,MEAS_TYPE,DATASOURCE_ID,TO_CHAR(CREATE_TIME,'x') AS CREATE_TIME,V00,V59 FROM SG_DB:SG_CON_PWRGRID_H1_MEA_2020 WHERE CREATE_TIME>='2020-06-30 23:00:00' AND CREATE_TIME<'2020-07-01 01:00:00' AND MEAS_TYPE='SYN_LOAD' ORDER BY CREATE_TIME"
            def page(n):
                request={'sql':sql,'pageSize':1,'pageIndex':n}
                return json.loads(t._exchange(('invoke x.getDataListBySQL('+json.dumps(request)+')\r\n').encode()).split(b'\ndubbo>')[0])['data']
            a,b=page(1),page(2)
            self.assertEqual(a['count'],2);self.assertEqual(b['count'],2)
            self.assertEqual(a['values'][0]['V59']['value'],123.98333333333333)
            self.assertEqual(b['values'][0]['V00']['value'],100)
    def test_network_guard_rejects_ip_and_dns(self):
        from fixtures.season_report_bus import block_network
        import socket
        with block_network():
            with socket.socket() as sock:
                with self.assertRaises(OSError):sock.connect(('127.0.0.1',1))
            with self.assertRaises(OSError):socket.getaddrinfo('example.invalid',80)
