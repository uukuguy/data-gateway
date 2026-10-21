import json
from pathlib import Path
import tempfile
import unittest
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


class TaskUITests(unittest.TestCase):
    def test_form_presets_save_export_and_same_origin_run_validation(self):
        from data_gateway.task_ui import create_task_app
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            app=create_task_app(ROOT/'examples/synthetic/gateway.json',None,root/'runs',root/'presets')
            with TestClient(app) as client:
                self.assertEqual(client.get('/').status_code,200)
                self.assertNotIn('DEEPSEEK_API_KEY',client.get('/api/config').text)
                saved=client.post('/api/presets',json={'name':'测试要求','requirements':{'delivery':{'format':'markdown'}}})
                self.assertEqual(saved.status_code,200)
                self.assertEqual(client.get('/api/presets').json()['presets'][0]['requirements']['delivery']['format'],'markdown')
                exported=client.post('/api/export',json={'kind':'skill','requirements':{}})
                self.assertIn('草稿',exported.text)
                self.assertEqual(client.post('/api/runs',json={'question':'测试','requirements':{}},headers={'origin':'https://other.example'}).status_code,403)
                self.assertEqual(client.get('/runs/not-a-run/report.html').status_code,404)
