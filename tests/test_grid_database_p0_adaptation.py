"""Offline P0 adaptation tests for grid-default (Dameng / SG-D5000 SQLite fixture)."""
import asyncio
import json
from pathlib import Path
import sqlite3
import sys

from data_gateway.progressive_discovery import Snapshot, canonical
from data_gateway.registered_contracts import RegisteredContracts
from data_gateway.registration_contract import validate_contract
from data_gateway.server import create_server
from data_gateway.service import Gateway
from data_gateway.toolset_management import ToolsetManagement
from grid_database.domain.business import OBJECTS
from tests.binding_fixture import write_saved_binding

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / 'src/data_gateway/assets/toolsets/defaults'
GRID_TOOLSET_FILES = sorted(p for p in DEFAULTS.glob('*.json') if not p.name.startswith('epri_'))


def _create_sqlite_sponsorship_fixture(tmp_path: Path):
    db_path = tmp_path / 'grid.sqlite'
    with sqlite3.connect(db_path) as con:
        con.executescript(
            """
            CREATE TABLE SG_CON_PWRGRID_B (
                ID TEXT PRIMARY KEY,
                NAME TEXT,
                PARENT_ID TEXT,
                LEVEL INTEGER
            );
            CREATE TABLE SG_CON_SUBSTATION_B (
                ID TEXT PRIMARY KEY,
                NAME TEXT,
                PG_ID TEXT,
                REGION TEXT
            );
            CREATE TABLE SG_CON_PLANT_B (
                ID TEXT PRIMARY KEY,
                NAME TEXT,
                CONNECTIVE_PG_ID TEXT
            );
            CREATE TABLE SG_DIC_REGION (
                CODE TEXT PRIMARY KEY,
                NAME TEXT
            );
            CREATE TABLE SG_META_TABLE (
                TABLE_NAME_ENG TEXT,
                TABLE_NAME_CHN TEXT,
                EFFECT_FLAG TEXT,
                NOTES TEXT
            );
            CREATE TABLE SG_META_PROPERTY (
                TABLE_NAME_ENG TEXT,
                PROPERTY_NAME_ENG TEXT,
                PROPERTY_NAME_CHN TEXT,
                EFFECT_FLAG TEXT,
                NOTES TEXT
            );

            INSERT INTO SG_CON_PWRGRID_B VALUES
                ('0101000000', '国网示例', NULL, 1001),
                ('0101130000', '冀北电网', '0101000000', 1003);
            INSERT INTO SG_CON_SUBSTATION_B VALUES
                ('01121308000298', '500kV千松坝站', '0101130000', '130826'),
                ('01121308000299', '220kV示例变电站', '0101130000', '130826');
            INSERT INTO SG_CON_PLANT_B VALUES
                ('01111300000001', '示例电厂', '0101130000');
            INSERT INTO SG_DIC_REGION VALUES
                ('130000', '河北省'),
                ('130826', '丰宁满族自治县');
            INSERT INTO SG_META_TABLE VALUES
                ('SG_CON_SUBSTATION_B', '变电站基本信息表', 'Y', '变电站');
            INSERT INTO SG_META_PROPERTY VALUES
                ('SG_CON_SUBSTATION_B', 'NAME', '名称', 'Y', '变电站名称');
            """
        )
    database = {
        'driver': 'sqlite',
        'source_id': 'grid-fixture-src',
        'snapshot_id': 'grid-fixture-snap-01',
        'data_path': 'grid.sqlite',
        'schemas': ['main'],
    }
    write_saved_binding(tmp_path, database)
    config = {
        'data_backend': 'database',
        'database': database,
        'database_series': [
            {
                'id': 'grid.minute',
                'object_table': 'main.SG_CON_PWRGRID_B',
                'object_type': '0101',
                'table_pattern': 'main.SG_CON_PWRGRID_H1_MEA_{year}',
                'value_columns': [f'V{i:02d}' for i in range(60)],
                'sample_seconds': 60,
                'bucket_seconds': 3600,
            },
            {
                'id': 'plant.quarter',
                'object_table': 'main.SG_CON_PLANT_B',
                'object_type': '0111',
                'table_pattern': 'main.SG_CON_PLANT_H15_MEA_{year}',
                'value_columns': [f'V{i:02d}' for i in range(4)],
                'sample_seconds': 900,
                'bucket_seconds': 3600,
            },
        ],
        'toolset_sources': [str(p) for p in GRID_TOOLSET_FILES],
        'limits': {'cache_path': None},
    }
    cfg_path = tmp_path / 'gateway.json'
    cfg_path.write_text(json.dumps(config, ensure_ascii=False), encoding='utf-8')
    return cfg_path


def test_grid_default_toolset_metadata_and_entry_tools(tmp_path, monkeypatch):
    assert len(GRID_TOOLSET_FILES) == 14
    declared_tools = {}
    for path in GRID_TOOLSET_FILES:
        doc = json.loads(path.read_text(encoding='utf-8'))
        validate_contract(doc)
        for tool in doc['tools']:
            declared_tools[tool['name']] = tool
    assert len(declared_tools) == 52
    for name, tool in declared_tools.items():
        cs = (tool.get('contract') or {}).get('capability_summary') or {}
        aliases = cs.get('search_aliases')
        companions = cs.get('companion_tools')
        assert cs.get('purpose'), name
        assert isinstance(aliases, list) and 1 <= len(aliases) <= 6, (name, aliases)
        assert isinstance(companions, list) and 1 <= len(companions) <= 6, (name, companions)
        for comp in companions:
            assert comp != name and comp in declared_tools, (name, comp)

    cfg_path = _create_sqlite_sponsorship_fixture(tmp_path)
    monkeypatch.setenv('DATA_GATEWAY_STATE_DIR', str(tmp_path / 'state'))
    gateway = Gateway.from_file(cfg_path)
    runtime = ToolsetManagement(gateway, tmp_path / 'state').runtime
    service = RegisteredContracts(runtime, [])
    snap = Snapshot(service, {'instance_id': 'inst-grid-p0'}, 'view-grid')
    catalog = snap.catalog({'view': 'tools', 'limit': 50})
    items = list(catalog['items'])
    while catalog.get('next_cursor'):
        catalog = snap.catalog({
            'view': 'tools',
            'limit': 50,
            'cursor': catalog['next_cursor'],
            'publication_revision': snap.revision,
        })
        items.extend(catalog['items'])

    grid_items = [row for row in items if row.get('provider_id') == 'grid-default']
    # 10 network_model tools and list_metric_coverage_index stay unpublished without optional config.
    assert len(grid_items) == 41
    published_names = {row['name'] for row in grid_items}

    for row in grid_items:
        cap = row['capability']
        sem = cap['semantics']
        assert cap['declaration_basis'] == 'provider_declared', row['name']
        assert cap['truncated_fields'] == [], (row['name'], cap['truncated_fields'])
        aliases = sem.get('search_aliases')
        companions = sem.get('companion_tools')
        assert isinstance(aliases, list) and 1 <= len(aliases) <= 6, (row['name'], aliases)
        expected_published = [
            c for c in declared_tools[row['name']]['contract']['capability_summary']['companion_tools']
            if c in published_names
        ]
        assert companions == expected_published, (row['name'], companions, expected_published)
        assert len(companions) >= 1, row['name']
        for comp in companions:
            assert comp != row['name'] and comp in published_names, (row['name'], comp)

    entries = set(catalog['entry_tools'])
    assert {
        'discover_data_inventory',
        'discover_object_catalog',
        'find_business_objects',
        'search_data_catalog',
    }.issubset(entries)


def test_grid_default_zero_source_call_profile_and_directory_facts(tmp_path, monkeypatch):
    cfg_path = _create_sqlite_sponsorship_fixture(tmp_path)
    monkeypatch.setenv('DATA_GATEWAY_STATE_DIR', str(tmp_path / 'state'))
    gateway = Gateway.from_file(cfg_path)
    server = create_server(gateway)

    # Guard database access to assert zero DB calls during resource reads.
    db_calls = []

    def fail_open(*args, **kwargs):
        db_calls.append((args, kwargs))
        raise AssertionError('resource read must not open the database')

    monkeypatch.setattr(gateway.data_sources, 'open_primary', fail_open)

    async def run():
        resources = {str(r.uri) for r in await server.list_resources()}
        assert 'gateway://instance-profile/v1' in resources
        assert 'gateway://directory-facts/v1' in resources
        assert 'gateway://source-access/v1' in resources

        raw_profile = list(await server.read_resource('gateway://instance-profile/v1'))[0].content
        assert len(canonical(json.loads(raw_profile))) <= 8192
        profile = json.loads(raw_profile)
        assert profile['schema'] == 'gateway-instance-profile/1'
        assert profile['active_source'] == 'grid-default'
        assert profile['provider_id'] == 'grid-default'
        assert profile['source_instance'] == 'grid-fixture-snap-01'
        assert profile['catalog_revision'].startswith('rev_')
        assert profile['schema_fingerprint'].startswith('sha256:')
        assert profile['time_coverage']['common_sample_seconds'] == [60, 900]
        assert profile['time_coverage']['default_timezone'] == 'Asia/Shanghai'
        assert profile['time_coverage']['window_semantics'] == 'left_closed_right_open'

        units = {u['domain']: u['default_unit'] for u in profile['unit_conventions']}
        assert units['active_power'] == 'MW'
        assert units['voltage'] == 'kV'
        assert units['frequency'] == 'Hz'

        domains = {d['object_type']: d for d in profile['entity_domains']}
        for slug in ('grid', 'plant', 'substation', 'generator', 'line', 'transformer'):
            assert slug in domains
            assert domains[slug]['source_table'].startswith('main.')
        assert domains['grid']['configured_series_mappings'] == ['grid.minute']
        assert domains['plant']['configured_series_mappings'] == ['plant.quarter']

        raw_facts = list(await server.read_resource('gateway://directory-facts/v1'))[0].content
        facts = json.loads(raw_facts)
        assert facts['schema'] == 'gateway-directory-facts/1'
        assert facts['provider_id'] == 'grid-default'
        assert facts['source_instance'] == profile['source_instance']
        assert facts['catalog_revision'] == profile['catalog_revision']
        assert facts['schema_fingerprint'] == profile['schema_fingerprint']
        assert {o['object_type'] for o in facts['object_types']} == set(OBJECTS)
        for obj in facts['object_types']:
            assert isinstance(obj['relations'], list)
            assert obj['source_table'].startswith('main.')
        assert {m['mapping_id'] for m in facts['series_mappings']} == {'grid.minute', 'plant.quarter'}

        access = json.loads(list(await server.read_resource('gateway://source-access/v1'))[0].content)
        assert access == {'schema': 'gateway-source-access/1', 'protected_tools': []}

    asyncio.run(run())
    assert db_calls == []


def test_grid_default_slice_view_and_dynamic_slice_closure(tmp_path, monkeypatch):
    cfg_path = _create_sqlite_sponsorship_fixture(tmp_path)
    monkeypatch.setenv('DATA_GATEWAY_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DATA_GATEWAY_ENABLE_DERIVED_PREVIEW', '1')
    server = create_server(Gateway.from_file(cfg_path))

    async def run():
        created = await server.call_tool('prepare_dynamic_slice', {
            'kind': 'records',
            'provider_id': 'grid-default',
            'table': 'main.SG_CON_SUBSTATION_B',
            'columns': ['ID', 'NAME'],
        })
        assert not created.isError, created.structuredContent
        actions = created.structuredContent['data']['actions']
        read_res = await server.call_tool(actions['read']['tool'], actions['read']['arguments'])
        assert read_res.structuredContent['status'] == 'ok'
        assert len(read_res.structuredContent['data']['rows']) == 2
        count_res = await server.call_tool(actions['count']['tool'], actions['count']['arguments'])
        assert count_res.structuredContent['data']['rows'] == [{'row_count': 2}]

        validated = await server.call_tool('validate_slice_view', {
            'tool': 'query_source_records',
            'arguments': {'table': 'main.SG_CON_SUBSTATION_B'},
            'semantic_view': 'substation_jurisdiction',
            'sample_parameters': {'substation_name': '千松坝站'},
        })
        assert not validated.isError, validated.structuredContent
        sample = validated.structuredContent['data']['sample']
        assert sample['admin_province'] == '河北省'
        assert sample['dispatch_provincial_grid'] == '冀北电网'
        validation_ref = validated.structuredContent['data']['validation_ref']

        saved = await server.call_tool('save_slice_view', {'validation_ref': validation_ref})
        assert not saved.isError, saved.structuredContent
        view_id = saved.structuredContent['data']['slice_view_id']

        listed = await server.call_tool('list_slice_views', {})
        assert len(listed.structuredContent['data']['views']) == 1

        ran = await server.call_tool('run_slice_view', {
            'slice_view_id': view_id,
            'parameters': {'substation_id': '01121308000298'},
        })
        assert not ran.isError, ran.structuredContent
        assert ran.structuredContent['data']['admin_province'] == '河北省'
        assert ran.structuredContent['data']['dispatch_provincial_grid'] == '冀北电网'

        profile = json.loads(list(await server.read_resource('gateway://instance-profile/v1'))[0].content)
        assert profile['verified_view_summary']['total_views'] == 1

    asyncio.run(run())


def test_national_bus_takes_precedence_when_coexisting_with_grid_default(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT / 'providers/epri-national-dispatch-bus/src'))
    contracts_dir = ROOT / 'providers/epri-national-dispatch-bus/contracts'
    cfg_path = _create_sqlite_sponsorship_fixture(tmp_path)
    config = json.loads(cfg_path.read_text(encoding='utf-8'))
    config['toolset_sources'].extend([
        str(contracts_dir / 'national_service_discovery.json'),
        str(contracts_dir / 'national_measurement_data.json'),
    ])
    config['tool_connections'] = {
        'epri-national-dispatch-bus': {
            'url': 'http://fixture',
            'token_file': __file__,
            'source_fingerprint': 'nat-fp-coexist',
            'state_path': str(tmp_path / 'nat-state'),
        }
    }
    cfg_path.write_text(json.dumps(config, ensure_ascii=False), encoding='utf-8')
    monkeypatch.setenv('DATA_GATEWAY_STATE_DIR', str(tmp_path / 'state'))
    server = create_server(Gateway.from_file(cfg_path))

    async def run():
        profile = json.loads(list(await server.read_resource('gateway://instance-profile/v1'))[0].content)
        assert profile['active_source'] == 'epri-national-dispatch-bus'
        assert profile['provider_id'] == 'epri-national-dispatch-bus'
        assert profile['source_instance'] == 'nat-fp-coexist'

        facts = json.loads(list(await server.read_resource('gateway://directory-facts/v1'))[0].content)
        assert facts['provider_id'] == 'epri-national-dispatch-bus'
        assert facts['source_instance'] == 'nat-fp-coexist'

    asyncio.run(run())
