"""Tests for progressive instance knowledge contracts (P0-P2)."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest

from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'providers/epri-national-dispatch-bus/src'))

from data_gateway.contracts import result  # noqa: E402
from data_gateway.progressive_discovery import canonical  # noqa: E402
from data_gateway.semantic_notes import MAX_SEMANTIC_NOTES_BYTES, build_semantic_notes  # noqa: E402
from data_gateway.server import create_server  # noqa: E402
from data_gateway.service import Gateway  # noqa: E402
from data_gateway.slice_proposals import (  # noqa: E402
    SliceProposalStore,
    validate_slice_view_proposal,
)


def _sample_proposal(instance_id='inst-1', catalog_revision='rev_123'):
    return {
        'schema': 'gateway-slice-view-proposal/1',
        'exported_at': '2026-12-20T02:00:00Z',
        'workspace': 'enterprise',
        'gateway': {
            'connection_id': 'conn_local',
            'instance_id': instance_id,
            'catalog_revision': catalog_revision,
        },
        'recipe': {
            'recipe_id': 'rcp_anhui_re_001',
            'title': '安徽电网新能源渗透率分钟级取数配方',
            'tool': 'prepare_national_measurement_query',
            'entity_anchors': [
                {'object_type': 'pwrgrid', 'object_id': '0101340000', 'label': '安徽电网'}
            ],
            'metric_bindings': [
                {'measurement_id': '16012001', 'label': '调度口径风电有功功率'},
                {'measurement_id': '51112001', 'label': '含低压分布式口径光伏有功功率'},
                {'measurement_id': '51032001', 'label': '含低压分布式口径发受电有功功率'},
            ],
            'parameter_template': {
                'datasource_id': '0021340000',
                'method': 'PwrgridConMeasure',
                'sample_seconds': 60,
            },
            'verified_hit_count': 4,
            'last_verified_at': '2026-12-19T20:20:24Z',
            'source_receipt_digests': ['sha256:' + 'a' * 64],
        },
        'related_quirks': [
            {
                'kind': 'catalog_table_mismatch',
                'target': '51032001',
                'summary': '定义表 SG_DEV_GENERATOR_B，通过 object_type_match 挂接电网对象可正常查询',
            }
        ],
    }


class ProgressiveKnowledgeContractTests(unittest.TestCase):
    def test_semantic_notes_respects_2kb_budget(self):
        long_notes = [
            {
                'measurement_id': f'5103200{i}',
                'kind': 'catalog_table_mismatch',
                'defined_table': 'SG_DEV_GENERATOR_B',
                'resolved_via': 'object_type_match',
                'note': '定义表不一致但可正常查询 ' * 10,
            }
            for i in range(12)
        ]
        notes = build_semantic_notes(
            sample_seconds=60,
            timezone='Asia/Shanghai',
            window_semantics='left_closed_right_open',
            unit_convention={'declared': None, 'domain_default': 'MW', 'basis': 'grid_industry_default'},
            binding_notes=long_notes,
        )
        self.assertIsNotNone(notes)
        self.assertLessEqual(len(canonical(notes)), MAX_SEMANTIC_NOTES_BYTES)

    def test_server_exposes_instance_profile_and_enriched_directory_facts(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            contracts_dir = Path(__file__).resolve().parents[1] / 'providers/epri-national-dispatch-bus/contracts'
            cfg_path = tmp / 'gw.json'
            cfg_path.write_text(json.dumps({
                'limits': {'cache_path': None},
                'toolset_sources': [
                    str(contracts_dir / 'national_service_discovery.json'),
                    str(contracts_dir / 'national_measurement_data.json'),
                ],
                'tool_connections': {
                    'epri-national-dispatch-bus': {
                        'url': 'http://fixture',
                        'token_file': __file__,
                        'source_fingerprint': 'nat-fp-profile',
                        'state_path': str(tmp / 'nat-state'),
                        'metric_defaults': {
                            'version': 'v9-test',
                            'entries': [
                                {
                                    'key': 'grid.solar.dist',
                                    'aliases': ['含低压分布式口径光伏有功功率'],
                                    'method': 'PwrgridConMeasure',
                                    'metric_id': '51112001',
                                    'name': '含低压分布式口径光伏有功功率',
                                }
                            ],
                        },
                    }
                },
            }))
            import os
            prev_state = os.environ.get('DATA_GATEWAY_STATE_DIR')
            os.environ['DATA_GATEWAY_STATE_DIR'] = str(tmp / 'gw-state')
            try:
                server = create_server(Gateway.from_file(cfg_path))
            finally:
                if prev_state is None:
                    os.environ.pop('DATA_GATEWAY_STATE_DIR', None)
                else:
                    os.environ['DATA_GATEWAY_STATE_DIR'] = prev_state

            async def run():
                resources = {str(r.uri) for r in await server.list_resources()}
                self.assertIn('gateway://instance-profile/v1', resources)
                self.assertIn('gateway://directory-facts/v1', resources)

                raw_profile = list(await server.read_resource('gateway://instance-profile/v1'))[0].content
                self.assertLessEqual(len(raw_profile.encode('utf-8')), 8192)
                profile = json.loads(raw_profile)
                self.assertEqual(profile['schema'], 'gateway-instance-profile/1')
                self.assertEqual(profile['active_source'], 'epri-national-dispatch-bus')
                self.assertEqual(profile['provider_id'], 'epri-national-dispatch-bus')
                self.assertEqual(profile['source_instance'], 'nat-fp-profile')
                self.assertTrue(profile['catalog_revision'].startswith('rev_'))
                self.assertTrue(profile['schema_fingerprint'].startswith('sha256:'))
                self.assertEqual(profile['time_coverage']['default_timezone'], 'Asia/Shanghai')
                self.assertEqual(profile['time_coverage']['window_semantics'], 'left_closed_right_open')
                self.assertTrue(any(u['default_unit'] == 'MW' for u in profile['unit_conventions']))
                self.assertTrue(any(d['object_type'] == 'pwrgrid' for d in profile['entity_domains']))

                raw_facts = list(await server.read_resource('gateway://directory-facts/v1'))[0].content
                facts = json.loads(raw_facts)
                self.assertEqual(facts['provider_id'], 'epri-national-dispatch-bus')
                self.assertEqual(facts['source_instance'], profile['source_instance'])
                self.assertEqual(facts['catalog_revision'], profile['catalog_revision'])
                self.assertEqual(facts['metrics'][0]['measurement_id'], '51112001')
                self.assertEqual(facts['metrics'][0]['unit'], 'MW')
                self.assertEqual(facts['metrics'][0]['source_table'], 'SG_CON_PWRGRID_B')

                # Calling discover_national_bus emits semantic_notes + catalog_revision
                res = await server._tool_manager.call_tool(
                    'discover_national_bus',
                    {'business_goal': '含低压分布式口径光伏有功功率'},
                )
                pkt = res.structuredContent
                self.assertEqual(pkt['provenance']['source_requests'], 0)
                self.assertEqual(pkt['provenance']['source_instance'], profile['source_instance'])
                self.assertEqual(pkt['provenance']['catalog_revision'], profile['catalog_revision'])
                self.assertEqual(
                    pkt['provenance']['semantic_notes']['unit_convention'],
                    {'declared': None, 'domain_default': 'MW', 'basis': 'grid_industry_default'},
                )

            asyncio.run(run())

    def test_proposal_validation_and_admin_review_workflow(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            good = _sample_proposal()
            checked = validate_slice_view_proposal(
                good,
                instance_id='inst-1',
                catalog_revision='rev_123',
                published_tools={'prepare_national_measurement_query'},
            )
            self.assertEqual(checked['status'], 'valid')
            self.assertFalse(checked['auto_published'])
            self.assertTrue(checked['compatibility']['instance_match'])
            self.assertTrue(checked['compatibility']['catalog_revision_match'])
            self.assertTrue(checked['compatibility']['tool_published'])

            # Reject secret fields
            bad_secret = _sample_proposal()
            bad_secret['recipe']['parameter_template']['token'] = 'secret-123'
            with self.assertRaisesRegex(ValueError, 'Forbidden credential'):
                validate_slice_view_proposal(bad_secret)

            # Reject plaintext series arrays
            bad_plain = _sample_proposal()
            bad_plain['recipe']['samples'] = [{'time': '2026-12-01T00:00:00+08:00', 'value': 123.4}]
            with self.assertRaisesRegex(ValueError, 'plaintext'):
                validate_slice_view_proposal(bad_plain)

            store = SliceProposalStore(tmp / 'proposals')
            rec = store.submit(good, instance_id='inst-1', catalog_revision='rev_123')
            self.assertEqual(rec['review_status'], 'pending_review')
            listed = store.list()
            self.assertEqual(len(listed), 1)
            reviewed = store.review('rcp_anhui_re_001', 'approved', 'Reviewed for r32')
            self.assertEqual(reviewed['review_status'], 'approved')

    def test_admin_toolsets_proposal_endpoints(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            contracts_dir = Path(__file__).resolve().parents[1] / 'providers/epri-national-dispatch-bus/contracts'
            cfg_path = tmp / 'gw.json'
            cfg_path.write_text(json.dumps({
                'limits': {'cache_path': None},
                'toolset_sources': [str(contracts_dir / 'national_service_discovery.json')],
                'tool_connections': {
                    'epri-national-dispatch-bus': {
                        'url': 'http://fixture',
                        'token_file': __file__,
                        'source_fingerprint': 'nat-fp-admin',
                        'state_path': str(tmp / 'nat-state'),
                    }
                },
            }))
            import os
            prev_state = os.environ.get('DATA_GATEWAY_STATE_DIR')
            os.environ['DATA_GATEWAY_STATE_DIR'] = str(tmp / 'gw-state')
            try:
                server = create_server(Gateway.from_file(cfg_path))
                app = server.streamable_http_app()
            finally:
                if prev_state is None:
                    os.environ.pop('DATA_GATEWAY_STATE_DIR', None)
                else:
                    os.environ['DATA_GATEWAY_STATE_DIR'] = prev_state

            client = TestClient(app)
            proposal = _sample_proposal()
            r1 = client.post('/admin/toolsets', json={'action': 'validate_slice_proposal', 'document': proposal})
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r1.json()['status'], 'valid')

            r2 = client.post('/admin/toolsets', json={'action': 'submit_slice_proposal', 'document': proposal})
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r2.json()['status'], 'pending_review')

            r3 = client.post('/admin/toolsets', json={'action': 'list_slice_proposals'})
            self.assertEqual(r3.status_code, 200)
            self.assertEqual(len(r3.json()['proposals']), 1)

            r4 = client.post(
                '/admin/toolsets',
                json={'action': 'review_slice_proposal', 'proposal_id': 'rcp_anhui_re_001', 'decision': 'approved'},
            )
            self.assertEqual(r4.status_code, 200)
            self.assertEqual(r4.json()['status'], 'approved')


if __name__ == '__main__':
    unittest.main()
