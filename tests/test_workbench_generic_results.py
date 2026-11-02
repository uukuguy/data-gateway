import json
from pathlib import Path
import subprocess
import unittest


class GenericWorkbenchResultsTests(unittest.TestCase):
    def render(self, value):
        html = (Path(__file__).parents[1] / 'src/data_gateway/assets/workbench.html').read_text()
        start = html.index('function renderResult(')
        end = html.index('\n', start)
        function = html[start:end]
        script = '''const elements={'result-status':{},'result-body':{}};
const $=id=>elements[id]||null;
const esc=x=>String(x);const statusNames={};const sectionNames={};const warningNames={};
const tabulate=rows=>JSON.stringify(rows);
const workbenchContracts={renderGuidance:()=>{}};
''' + function + '\nrenderResult(' + json.dumps({'response': {'structuredContent': value}, 'state': {'elapsed_seconds': 0}}) + ',"external_read",{});console.log(elements["result-body"].innerHTML);'
        returned = subprocess.run(['node', '-e', script], text=True, capture_output=True, check=True)
        return returned.stdout

    def test_raw_registered_result_is_not_misreported_as_empty(self):
        rendered = self.render({'value': 'synthetic-echo'})
        self.assertNotIn('本次没有返回数据', rendered)
        self.assertIn('synthetic-echo', rendered)

    def test_raw_data_property_does_not_imply_gateway_envelope(self):
        rendered = self.render({'data': {'n': 2}, 'unit': 'MW'})
        self.assertIn('"unit": "MW"', rendered.split('完整 MCP 响应')[0])

    def test_gateway_empty_envelope_keeps_explicit_empty_result(self):
        rendered = self.render({'status': 'unavailable', 'data': None, 'gaps': [], 'provenance': {}})
        self.assertIn('本次没有返回数据', rendered)
