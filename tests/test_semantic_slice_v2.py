"""End-to-end acceptance for a registered semantic slice over synthetic data."""
import asyncio
import json
import sqlite3

from data_gateway.server import create_server
from data_gateway.service import Gateway
from tests.binding_fixture import write_saved_binding


def test_substation_jurisdiction_semantic_slice(tmp_path, monkeypatch):
    db_path = tmp_path / 'data.sqlite'
    with sqlite3.connect(db_path) as db:
        db.executescript('''
            CREATE TABLE SG_CON_SUBSTATION_B (ID TEXT PRIMARY KEY, NAME TEXT, PG_ID TEXT, REGION TEXT);
            CREATE TABLE SG_CON_PWRGRID_B (ID TEXT PRIMARY KEY, NAME TEXT, PARENT_ID TEXT, LEVEL TEXT);
            CREATE TABLE SG_DIC_REGION (CODE TEXT PRIMARY KEY, NAME TEXT, PARENT_CODE TEXT);
            INSERT INTO SG_CON_SUBSTATION_B VALUES
                ('s1','500kV千松坝站','g1','130000'),
                ('s2','220kV白土窑一站','g1','130000'),
                ('s3','110kV白土窑二站','g1','130000');
            INSERT INTO SG_CON_PWRGRID_B VALUES ('g1','张家口电网','g2','1004'), ('g2','冀北电网',NULL,'1003');
            INSERT INTO SG_DIC_REGION VALUES ('130000','河北省',NULL);
        ''')
    database = {'driver': 'sqlite', 'source_id': 'fixture', 'data_path': 'data.sqlite', 'schemas': ['main']}
    write_saved_binding(tmp_path, database)
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'data_backend': 'database', 'database': database}))
    monkeypatch.setenv('DATA_GATEWAY_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DATA_GATEWAY_ENABLE_DERIVED_PREVIEW', '1')

    async def run():
        server = create_server(Gateway.from_file(config))
        def aliases(tools):
            discovery = next(t for t in tools if t.name == 'list_slice_views')
            return discovery.meta['data-gateway/capability']['semantics']['search_aliases']
        assert '归哪个省网' not in aliases(await server.list_tools())
        initial = server._tool_manager.progressive_snapshot()
        verified = (await server.call_tool('validate_slice_view', {
            'tool': 'query_source_records', 'arguments': {'table': 'main.SG_CON_SUBSTATION_B'},
            'semantic_view': 'substation_jurisdiction',
            'sample_parameters': {'substation_name': '千松坝站'},
        })).structuredContent
        assert verified['status'] == 'ok', verified
        saved = (await server.call_tool('save_slice_view', {
            'validation_ref': verified['data']['validation_ref'],
        })).structuredContent
        view_id = saved['data']['slice_view_id']
        updated = server._tool_manager.progressive_snapshot()
        assert updated.revision != initial.revision
        assert '归哪个省网' in aliases(await server.list_tools())
        from mcp.types import ToolAnnotations
        def new_catalog_tool() -> str:
            return "ok"
        server._tool_manager.platform.add_tool(new_catalog_tool, annotations=ToolAnnotations(
            readOnlyHint=True, destructiveHint=False, openWorldHint=False))
        with_tool = server._tool_manager.progressive_snapshot()
        assert with_tool.revision != updated.revision
        assert 'new_catalog_tool' in {row['name'] for row in with_tool.entries.values()}
        async def execute(name):
            return (await server.call_tool('run_slice_view', {
                'slice_view_id': view_id, 'parameters': {'substation_name': name},
            })).structuredContent
        unique = await execute('千松坝站')
        assert unique['status'] == 'ok', unique
        alias = (await server.call_tool('run_slice_view', {'view_id': view_id, 'substation_name': '千松坝站'})).structuredContent
        assert alias['data'] == unique['data']
        data = unique['data']
        assert data['matched_by'] == 'normalized_contains'
        assert data['admin_province'] == '河北省'
        assert data['dispatch_provincial_grid'] == '冀北电网'
        assert data['source_refs']
        ambiguous = await execute('白土窑')
        assert ambiguous['status'] == 'ambiguous' or ambiguous['data']['status'] == 'ambiguous'
        assert len(ambiguous['data']['ambiguous_candidates']) == 2
        from data_gateway.provider_access import ProviderGrant, access_scope
        from data_gateway.progressive_discovery import encode_request

        async def catalog():
            uri = 'gateway://discovery/v1/catalog/' + encode_request({'view': 'tools', 'limit': 1})
            resources = list(await server.read_resource(uri))
            return json.loads(resources[0].content)
        search = await server.call_tool('list_slice_views', {'query': '千松坝站归哪个省网'})
        hit = search.structuredContent['data']['views'][0]
        assert hit['slice_view_id'] == view_id
        assert '归哪个省网' in hit['search_aliases']
        assert 'run_slice_view' in hit['companion_tools']
        detail = await server.call_tool('describe_slice_view', {'slice_view_id': view_id})
        assert detail.structuredContent['data']['capabilities'] == hit['capabilities']
        before = await catalog()
        assert before['verified_view_summary']['total_verified'] == 1
        coverage = before['verified_view_summary']['coverage_by_entity']
        station = next(entry for entry in coverage if entry['entity_type'] == 'substation')
        assert station['capabilities'] == ['行政省份与调度省网归属']
        with access_scope(ProviderGrant(frozenset())):
            assert '归哪个省网' not in aliases(await server.list_tools())
            restricted = await catalog()
            assert restricted['verified_view_summary']['coverage_by_entity'] == []
            assert restricted['verified_view_summary']['total_verified'] == 0
        with sqlite3.connect(db_path) as db:
            db.execute('ALTER TABLE SG_CON_SUBSTATION_B DROP COLUMN REGION')
        drift = await execute('千松坝站')
        assert any(gap.get('reason') == 'revalidation_required' for gap in drift.get('gaps', [])), drift

        after = await catalog()
        assert after['verified_view_summary']['total_verified'] == 0
        assert after['publication_revision'] != before['publication_revision']

    asyncio.run(run())


def test_national_substation_jurisdiction_semantic_slice(tmp_path, monkeypatch):
    from pathlib import Path
    from data_gateway.contracts import result
    from data_gateway.progressive_discovery import encode_request
    from data_gateway.toolset_runtime import ToolsetRuntime, as_result

    root = Path(__file__).resolve().parents[1]
    paths = [str(p) for p in (root / 'providers/epri-national-dispatch-bus/contracts').glob('*.json')]
    token = tmp_path / 'national.token'
    token.write_text('fixture-token')
    config = tmp_path / 'gateway.json'
    config.write_text(json.dumps({
        'toolset_sources': paths,
        'tool_connections': {'epri-national-dispatch-bus': {
            'url': 'http://fixture', 'token_file': str(token),
            'state_path': str(tmp_path / 'nat-state'), 'source_fingerprint': 'fixture',
        }},
    }))
    monkeypatch.setenv('DATA_GATEWAY_STATE_DIR', str(tmp_path / 'gw-state'))
    monkeypatch.setenv('DATA_GATEWAY_ENABLE_DERIVED_PREVIEW', '1')

    schema_dropped = {'value': False}
    jobs = {}

    async def fake_national(runtime, name, args):
        if name == 'search_national_directory' and args.get('kind') == 'fields':
            if args['table'] == 'SG_CON_SUBSTATION_B':
                cols = ['ID', 'NAME', 'PG_ID'] if schema_dropped['value'] else ['ID', 'NAME', 'PG_ID', 'REGION']
                return as_result(result('ok', {'rows': [{'PROPERTY_NAME_ENG': c, 'DATA_TYPE': 'VARCHAR'} for c in cols]}))
            if args['table'] == 'SG_CON_PWRGRID_B':
                return as_result(result('ok', {'rows': [{'PROPERTY_NAME_ENG': c, 'DATA_TYPE': 'VARCHAR'} for c in ('ID', 'NAME', 'PARENT_ID', 'LEVEL')]}))
        if name == 'query_national_model_records':
            if args['table'] == 'SG_CON_SUBSTATION_B':
                f = args.get('filters') or {}
                if f.get('ID') == '01121308000298' or f.get('NAME') == '500kV千松坝站':
                    return as_result(result('ok', {
                        'rows': [{'ID': '01121308000298', 'NAME': '500kV千松坝站', 'PG_ID': '张家口电网', 'REGION': '河北省承德市丰宁满族自治县'}],
                        'codes': [{'ID': '01121308000298', 'PG_ID': '0101130800', 'REGION': 130826}],
                    }))
                return as_result(result('ok', {'rows': [], 'codes': []}))
            if args['table'] == 'SG_CON_PWRGRID_B':
                gid = (args.get('filters') or {}).get('ID')
                if gid == '0101130800':
                    return as_result(result('ok', {
                        'rows': [{'ID': '0101130800', 'NAME': '张家口电网', 'PARENT_ID': '0101990901', 'LEVEL': '地调'}],
                        'codes': [{'ID': '0101130800', 'PARENT_ID': '0101990901', 'LEVEL': 1004}],
                    }))
                if gid == '0101990901':
                    return as_result(result('ok', {
                        'rows': [{'ID': '0101990901', 'NAME': '冀北电网', 'PARENT_ID': None, 'LEVEL': '省级'}],
                        'codes': [{'ID': '0101990901', 'PARENT_ID': None, 'LEVEL': 1003}],
                    }))
        if name == 'prepare_national_query':
            val = args['filters'][0]['value']
            jid = 'job' + str(len(jobs) + 1)
            jobs[jid] = val
            return as_result(result('ok', {'job_id': jid}))
        if name == 'advance_national_query':
            return as_result(result('ok', {'job_id': args['job_id'], 'state': 'succeeded'}))
        if name == 'read_national_result':
            val = jobs[args['job_id']]
            if '千松坝' in val:
                return as_result(result('ok', {
                    'rows': [{'ID': '01121308000298', 'NAME': '500kV千松坝站', 'PG_ID': '0101130800', 'REGION': 130826}],
                    'source_codes': [{}],
                }))
            if '白土窑' in val:
                return as_result(result('ok', {
                    'rows': [
                        {'ID': '01121307000375', 'NAME': '500kV白土窑变电站', 'PG_ID': '0101130700', 'REGION': 130724},
                        {'ID': '01126500000130', 'NAME': '白土窑变', 'PG_ID': '0101650100', 'REGION': 650100},
                    ],
                    'source_codes': [{}, {}],
                }))
            return as_result(result('ok', {'rows': [], 'source_codes': []}))
        raise AssertionError(f'Unexpected national tool call: {name}, {args}')

    monkeypatch.setattr(ToolsetRuntime, 'call', fake_national)

    async def run():
        server = create_server(Gateway.from_file(config))
        initial = server._tool_manager.progressive_snapshot()
        verified = (await server.call_tool('validate_slice_view', {
            'tool': 'query_national_model_records',
            'arguments': {'domain': 'container', 'table': 'SG_CON_SUBSTATION_B'},
            'semantic_view': 'substation_jurisdiction',
            'sample_parameters': {'substation_name': '千松坝站'},
        })).structuredContent
        assert verified['status'] == 'ok', verified
        saved = (await server.call_tool('save_slice_view', {
            'validation_ref': verified['data']['validation_ref'],
        })).structuredContent
        view_id = saved['data']['slice_view_id']
        assert server._tool_manager.progressive_snapshot().revision != initial.revision

        listed = (await server.call_tool('list_slice_views', {'query': '归哪个省网'})).structuredContent
        assert listed['data']['views'][0]['provider_id'] == 'epri-national-dispatch-bus'
        assert '归哪个省网' in listed['data']['views'][0]['search_aliases']

        unique = (await server.call_tool('run_slice_view', {
            'slice_view_id': view_id, 'parameters': {'substation_name': '千松坝站'},
        })).structuredContent
        assert unique['status'] == 'ok', unique
        assert unique['data']['matched_by'] == 'normalized_contains'
        assert unique['data']['admin_province'] == '河北省'
        assert unique['data']['dispatch_provincial_grid'] == '冀北电网'

        by_id = (await server.call_tool('run_slice_view', {
            'slice_view_id': view_id, 'parameters': {'substation_id': '01121308000298'},
        })).structuredContent
        assert by_id['status'] == 'ok' and by_id['data']['matched_by'] == 'exact'

        ambiguous = (await server.call_tool('run_slice_view', {
            'slice_view_id': view_id, 'parameters': {'substation_name': '白土窑'},
        })).structuredContent
        assert ambiguous['data']['status'] == 'ambiguous'
        assert len(ambiguous['data']['ambiguous_candidates']) == 2

        missing = (await server.call_tool('run_slice_view', {
            'slice_view_id': view_id, 'parameters': {'substation_name': '不存在站'},
        })).structuredContent
        assert missing['data']['status'] == 'not_found'

        uri = 'gateway://discovery/v1/catalog/' + encode_request({'view': 'tools', 'limit': 1})
        before = json.loads(list(await server.read_resource(uri))[0].content)
        assert before['verified_view_summary']['total_verified'] == 1

        schema_dropped['value'] = True
        drift = (await server.call_tool('run_slice_view', {
            'slice_view_id': view_id, 'parameters': {'substation_name': '千松坝站'},
        })).structuredContent
        assert any(g.get('reason') == 'revalidation_required' for g in drift.get('gaps', [])), drift
        after = json.loads(list(await server.read_resource(uri))[0].content)
        assert after['verified_view_summary']['total_verified'] == 0

    asyncio.run(run())
