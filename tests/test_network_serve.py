import json
from pathlib import Path
import tempfile
import socket
import unittest
from scripts.serve_network import connection_config, advertised_url, check_port

class NetworkServeTests(unittest.TestCase):
    def test_persistent_token_and_public_connection_details(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'connection.json'
            a=connection_config(path,'http://192.0.2.4:18001/mcp')
            b=connection_config(path,'http://192.0.2.5:18001/mcp')
            self.assertEqual(a['headers'],b['headers'])
            self.assertEqual(b['url'],'http://192.0.2.5:18001/mcp')
            self.assertEqual(path.stat().st_mode&0o777,0o600)
    def test_port_check_rejects_listener_but_allows_restarting_closed_connections(self):
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            listener.bind(('127.0.0.1',0));port=listener.getsockname()[1];listener.listen()
            with self.assertRaises(ValueError):check_port('127.0.0.1',port)
            with socket.create_connection(('127.0.0.1',port)) as client:
                accepted,_=listener.accept();accepted.close()
                client.recv(1)
        check_port('127.0.0.1',port)

    def test_public_host_validation(self):
        self.assertEqual(advertised_url('gateway.example',8000),'http://gateway.example:8000/mcp')
        self.assertEqual(advertised_url('127.0.0.1',18001),'http://127.0.0.1:18001/mcp')
        self.assertEqual(advertised_url('localhost',18001),'http://localhost:18001/mcp')
        self.assertEqual(advertised_url('host.docker.internal',18001),'http://host.docker.internal:18001/mcp')
        for host in ['0.0.0.0','http://x/mcp','x/path','x\nBad: header']:
            with self.assertRaises(ValueError):advertised_url(host,8000)
