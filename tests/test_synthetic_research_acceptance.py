import json, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / 'docs/validation/synthetic-research-suite-20261111/report.json'
NOTES = ['2026年夏季窗口', 'SYN_扩展表', '分钟值由15分钟信号零阶保持']
TOOLS = ['search_data_catalog', 'describe_data_table', 'find_business_objects', 'get_business_object', 'query_source_records', 'query_database_series']

class ResearchAcceptanceTests(unittest.TestCase):
    def test_report_passed_for_research_profile(self):
        report = json.loads(REPORT.read_text())
        self.assertEqual(report['status'], 'passed')
        self.assertEqual(report['profile'], 'research')
        self.assertEqual(report['seed'], 20261028)
        self.assertEqual(report['source_notes'], NOTES)
        self.assertEqual(report['origin'], 'synthetic')
        self.assertEqual(report['source_id'], 'synthetic-grid-library-v1')
        self.assertEqual([item['tool'] for item in report['tools']], TOOLS)
        for item in report['tools']:
            self.assertIn(item['status'], {'ok', 'partial'})
            self.assertEqual(item['origin'], 'synthetic')
            self.assertGreater(item['row_count'], 0)
        series = next(item for item in report['tools'] if item['tool'] == 'query_database_series')
        self.assertEqual(series['object_id'], 'SYN-PROVINCE-0')
        self.assertEqual(series['measurement_id'], 'LOAD_MW')
        self.assertIn('metadata.sqlite', report['logical_hashes'])
        self.assertIn('data.sqlite', report['logical_hashes'])
