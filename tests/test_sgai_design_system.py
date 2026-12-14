import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.testclient import TestClient

from data_gateway.release_check import check_resources
from data_gateway.task_ui import create_task_app

ROOT = Path(__file__).resolve().parents[1]


class SgaiDesignSystemTests(unittest.TestCase):
    def test_sgai_shared_assets_served_with_expected_tokens_and_types(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = create_task_app(ROOT / 'examples/synthetic/gateway.json', None, root / 'runs', root / 'presets')
            with TestClient(app) as client:
                mark = client.get('/assets/mark.svg')
                self.assertEqual(mark.status_code, 200)
                self.assertIn('image/svg+xml', mark.headers['content-type'])
                self.assertIn('#165965', mark.text)
                self.assertIn('#7CEAD6', mark.text)

                tokens = client.get('/assets/sgai-tokens.css')
                self.assertEqual(tokens.status_code, 200)
                self.assertIn('text/css', tokens.headers['content-type'])
                for expected in ('#136b73', '#101e26', '#6ad7c3', '#f4f3ed', '[data-theme="dark"]'):
                    self.assertIn(expected, tokens.text)

                shell_css = client.get('/assets/sgai-shell.css')
                self.assertEqual(shell_css.status_code, 200)
                self.assertIn('text/css', shell_css.headers['content-type'])
                for expected in (
                    '.badge.is-verified',
                    '.badge.is-knowledge',
                    '.badge.is-synthetic',
                    '.badge.is-gap',
                    '.badge.is-blocked',
                    'dialog#sgai-cmdk',
                    'body.rail-compact',
                    'body.rail-closed',
                ):
                    self.assertIn(expected, shell_css.text)

                shell_js = client.get('/assets/sgai-shell.js')
                self.assertEqual(shell_js.status_code, 200)
                self.assertIn('javascript', shell_js.headers['content-type'])
                self.assertIn('sgai-cmdk', shell_js.text)

    def test_workbench_and_auxiliary_pages_use_sgai_shell_without_unicode_nav_symbols(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = create_task_app(ROOT / 'examples/synthetic/gateway.json', None, root / 'runs', root / 'presets')
            with TestClient(app) as client:
                for path in ('/', '/bus-catalog', '/database-catalog', '/monitor', '/diagnostics', '/mcp-services', '/cache'):
                    resp = client.get(path)
                    self.assertEqual(resp.status_code, 200, path)
                    html = resp.text
                    for marker in (
                        '/assets/mark.svg',
                        '/assets/sgai-tokens.css',
                        '/assets/sgai-shell.css',
                        '/assets/sgai-shell.js',
                        'id="nav-menu-btn"',
                        'id="rail-compact-btn"',
                        'id="rail-close-btn"',
                        'class="rail-bar"',
                        'class="rail-family"',
                        '业务数据网关',
                        'BUSINESS DATA GATEWAY',
                        'id="cmdk-trigger"',
                        'id="theme-toggle"',
                    ):
                        self.assertIn(marker, html, f'{path} missing {marker}')
                    aside = html.split('<aside', 1)[1].split('</aside>', 1)[0]
                    for sym in ('◈', '▤', '▦', '⌘', '◷', '∿', '≋', '◫', 'ⓘ'):
                        self.assertNotIn(sym, aside, f'{path} still contains unicode nav symbol {sym}')
                    self.assertGreaterEqual(len(re.findall(r'class="nav-icon"[^>]*><svg', aside)), 9)

                analysis = client.get('/analysis')
                self.assertEqual(analysis.status_code, 200)
                self.assertIn('/assets/mark.svg', analysis.text)
                self.assertIn('/assets/sgai-tokens.css', analysis.text)
                self.assertIn('<title>业务数据网关 · 环境未标明</title>', analysis.text)

                home_html = client.get('/').text
                self.assertIn('<title>业务数据网关 · 环境未标明</title>', home_html)
                self.assertIn("document.title='业务数据网关 · '+label;", home_html)
                self.assertNotIn("document.title='业务数据网关 · '+pageTitle", home_html)
                self.assertNotIn('document.title=label+', home_html)
                self.assertIn('<title>业务数据网关 · 环境未标明</title>', client.get('/bus-catalog').text)
                self.assertIn('<title>业务数据网关 · 环境未标明</title>', client.get('/monitor').text)

    def test_browser_tab_title_reflects_deployment_label(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = create_task_app(ROOT / 'examples/synthetic/gateway.json', None, root / 'runs', root / 'presets')
            with TestClient(app) as client:
                for env_id, expected_label in (('local_integration', '本机联调'), ('sanqu_trial', '三区试用')):
                    with patch.dict(os.environ, {'DATA_GATEWAY_ENVIRONMENT': env_id}):
                        expected_title = f'<title>业务数据网关 · {expected_label}</title>'
                        for route in ('/', '/bus-catalog', '/monitor', '/analysis'):
                            resp = client.get(route)
                            self.assertEqual(resp.status_code, 200, route)
                            self.assertIn(expected_title, resp.text, f'{env_id} {route}')

    def test_release_check_verifies_sgai_assets(self):
        report = check_resources(ROOT / 'src/data_gateway')
        self.assertEqual(report['status'], 'passed')
