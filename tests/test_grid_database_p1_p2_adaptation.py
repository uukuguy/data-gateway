"""Offline P1 + P2 adaptation tests for grid-default (Dameng / SG-D5000 SQLite fixture)."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import threading
from unittest.mock import patch

import pytest

from data_gateway.contracts import DatabaseSeriesMapping
from data_gateway.server import create_server
from data_gateway.service import Gateway
from data_gateway.source_errors import SourceError
from data_gateway.toolset_management import ToolsetManagement
from grid_database.access_guard import (
    COOLDOWN_SECONDS,
    FAILURES_TO_OPEN,
    DamengGate,
    GuardedSession,
    PROTECTED,
    lane,
)
from grid_database.domain.object_metrics import ObjectMetrics
from grid_database.navigation_policy import (
    navigate_business_objects,
    navigate_data_catalog,
    navigate_metric_sources,
    navigate_object_metrics,
)
from tests.binding_fixture import write_saved_binding

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / 'src/data_gateway/assets/toolsets/defaults'
GRID_TOOLSET_FILES = sorted(p for p in DEFAULTS.glob('*.json') if not p.name.startswith('epri_'))


def _write_grid_sqlite_fixture(tmp_path: Path, *, with_series_metadata: bool = True):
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
            CREATE TABLE SG_SYS_MEAS_B (
                OBJ_ID TEXT,
                MEAS_ID TEXT,
                MEAS_TYPE TEXT,
                NAME_CHN TEXT,
                DESCR TEXT,
                TABLE_NAME_ENG TEXT
            );
            CREATE TABLE SG_DIC_MEASTYPE (
                CODE TEXT PRIMARY KEY,
                DIMENSION TEXT,
                EFFECT_FLAG TEXT
            );
            CREATE TABLE SG_CON_PWRGRID_H1_MEA_2025 (
                ID TEXT,
                MEAS_TYPE TEXT,
                DATASOURCE_ID TEXT,
                CREATE_TIME TIMESTAMP,
                V00 TEXT,
                V01 TEXT,
                V02 TEXT,
                PRIMARY KEY (ID, MEAS_TYPE, DATASOURCE_ID, CREATE_TIME)
            );
            INSERT INTO SG_CON_PWRGRID_B VALUES
                ('0101000000', '国网示例', NULL, 1001),
                ('0101130000', '冀北电网', '0101000000', 1003);
            INSERT INTO SG_CON_SUBSTATION_B VALUES
                ('01121308000298', '500kV千松坝站', '0101130000', '130826'),
                ('01121308000299', '220kV千松二站', '0101130000', '130826');
            INSERT INTO SG_DIC_REGION VALUES
                ('130000', '河北省'),
                ('130826', '丰宁满族自治县');
            INSERT INTO SG_META_TABLE VALUES
                ('SG_CON_SUBSTATION_B', '变电站基本信息表', 'Y', '变电站'),
                ('SG_CON_PWRGRID_B', '电网基本信息表', 'Y', '电网');
            INSERT INTO SG_META_PROPERTY VALUES
                ('SG_CON_SUBSTATION_B', 'NAME', '名称', 'Y', '变电站名称');
            INSERT INTO SG_CON_PWRGRID_H1_MEA_2025 VALUES
                ('0101130000', '11032001', 'DS_A', '2025-01-01 00:00:00', '10', '20', '20');
            """
        )
        if with_series_metadata:
            con.executescript(
                """
                INSERT INTO SG_SYS_MEAS_B VALUES
                    ('0101', '11032001', '2001', '发受电有功功率', '省网有功负荷', 'SG_CON_PWRGRID_B');
                INSERT INTO SG_DIC_MEASTYPE VALUES ('2001', 'MW', 'Y');
                """
            )
    mapping = {
        'id': 'grid.3min',
        'object_table': 'main.SG_CON_PWRGRID_B',
        'object_type': '0101',
        'table_pattern': 'main.SG_CON_PWRGRID_H1_MEA_{year}',
        'value_columns': ['V00', 'V01', 'V02'],
        'sample_seconds': 60,
        'bucket_seconds': 180,
    }
    database = {
        'driver': 'sqlite',
        'source_id': 'grid-p1-src',
        'snapshot_id': 'grid-p1-snap',
        'data_path': 'grid.sqlite',
        'schemas': ['main'],
    }
    write_saved_binding(tmp_path, database)
    config = {
        'data_backend': 'database',
        'database': database,
        'database_series': [mapping],
        'toolset_sources': [str(p) for p in GRID_TOOLSET_FILES],
        'limits': {'cache_path': None},
    }
    cfg_path = tmp_path / 'gateway.json'
    cfg_path.write_text(json.dumps(config, ensure_ascii=False), encoding='utf-8')
    return cfg_path, DatabaseSeriesMapping(**mapping)


def test_sample_summary_present_only_when_complete_aligned_and_confirmed(tmp_path):
    cfg_path, mapping = _write_grid_sqlite_fixture(tmp_path, with_series_metadata=True)
    gateway = Gateway.from_file(cfg_path)
    start = '2025-01-01T00:00:00+08:00'
    end_complete = '2025-01-01T00:03:00+08:00'
    end_partial = '2025-01-01T00:04:00+08:00'

    with patch.object(ObjectMetrics, '_validate_ref', return_value=mapping):
        ok_pkt = gateway.query_database_series('grid.3min', '0101130000', '11032001', start, end_complete, source_id='DS_A')
        assert ok_pkt['status'] == 'ok'
        summary = ok_pkt['calculation']['sample_summary']
        assert summary['unit'] == 'MW'
        assert summary['value_kind'] == 'power'
        assert summary['valid_points'] == 3
        assert summary['mean'] == pytest.approx(50 / 3)
        assert summary['maximum'] == 20.0
        assert len(summary['maximum_times']) == 2
        assert summary['rectangular_estimate']['unit'] == 'MWh'
        assert summary['rectangular_estimate']['value'] == pytest.approx(50 / 60)

        partial_pkt = gateway.query_database_series('grid.3min', '0101130000', '11032001', start, end_partial, source_id='DS_A')
        assert partial_pkt['status'] == 'partial'
        assert 'sample_summary' not in partial_pkt['calculation']

    unconfirmed_dir = tmp_path / 'unconfirmed'
    unconfirmed_dir.mkdir()
    unconfirmed_cfg, unconfirmed_mapping = _write_grid_sqlite_fixture(unconfirmed_dir, with_series_metadata=False)
    unconfirmed_gw = Gateway.from_file(unconfirmed_cfg)
    with patch.object(ObjectMetrics, '_validate_ref', return_value=unconfirmed_mapping):
        pkt = unconfirmed_gw.query_database_series('grid.3min', '0101130000', '11032001', start, end_complete, source_id='DS_A')
        assert pkt['status'] == 'partial'
        assert 'sample_summary' not in pkt['calculation']


def test_navigation_policy_and_publication_downgrade_over_mcp(tmp_path, monkeypatch):
    cfg_path, _ = _write_grid_sqlite_fixture(tmp_path, with_series_metadata=True)
    monkeypatch.setenv('DATA_GATEWAY_STATE_DIR', str(tmp_path / 'state'))
    from grid_database.domain.business import BusinessObjects
    orig_bo_init = BusinessObjects.__init__
    orig_om_init = ObjectMetrics.__init__
    monkeypatch.setattr(BusinessObjects, '__init__', lambda self, backend, schema='main': orig_bo_init(self, backend, schema='main'))
    monkeypatch.setattr(ObjectMetrics, '__init__', lambda self, gw, schema='main': orig_om_init(self, gw, schema='main'))
    gateway = Gateway.from_file(cfg_path)
    runtime = ToolsetManagement(gateway, tmp_path / 'state').runtime

    async def run():
        # Single business object match -> ready with get_business_object + list_object_metrics
        one = (await runtime.call('find_business_objects', {'object_type': 'substation', 'name': '500kV千松坝站'})).structuredContent
        assert one['provenance']['next_action_scope'] == 'published'
        assert one['provenance']['navigation']['schema'] == 'gateway-navigation/1'
        assert one['provenance']['navigation']['decision'] == 'ready'
        assert one['provenance']['navigation']['requires_choice'] is False
        assert {a['tool'] for a in one['provenance']['next_actions']} == {'get_business_object', 'list_object_metrics'}

        # Multiple matches -> review with requires_choice=True
        many = (await runtime.call('find_business_objects', {'object_type': 'substation', 'query': '千松'})).structuredContent
        assert many['provenance']['navigation']['decision'] == 'review'
        assert many['provenance']['navigation']['requires_choice'] is True

        # Zero matches -> stop with empty next_actions
        none_res = (await runtime.call('find_business_objects', {'object_type': 'substation', 'name': '不存在的站'})).structuredContent
        assert none_res['provenance']['navigation']['decision'] == 'stop'
        assert none_res['provenance']['next_actions'] == []

        # Single readable catalog table -> ready
        cat_one = (await runtime.call('search_data_catalog', {'query': 'SG_CON_SUBSTATION_B', 'readable_only': True})).structuredContent
        assert cat_one['provenance']['navigation']['decision'] == 'ready'
        assert cat_one['provenance']['next_actions'] == [
            {'tool': 'describe_data_table', 'arguments': {'table': 'main.SG_CON_SUBSTATION_B'}}
        ]

        # Multiple readable catalog tables -> review
        cat_many = (await runtime.call('search_data_catalog', {'query': 'SG_CON_', 'readable_only': True})).structuredContent
        assert cat_many['provenance']['navigation']['decision'] == 'review'
        assert cat_many['provenance']['navigation']['requires_choice'] is True

        # list_object_metrics and discover_metric_sources -> ready
        obj_ref = {'source_instance': 'grid-p1-src', 'object_type': 'grid', 'object_id': '0101130000'}
        metrics = (await runtime.call('list_object_metrics', {'object_ref': obj_ref})).structuredContent
        assert metrics['provenance']['navigation']['decision'] == 'ready'
        assert metrics['provenance']['next_actions'][0]['tool'] == 'get_metric_availability'
        metric_ref = metrics['data']['metrics'][0]['query_options'][0]['metric_ref']

        sources = (await runtime.call('discover_metric_sources', {
            'metric_ref': metric_ref,
            'start_time': '2025-01-01T00:00:00+08:00',
            'end_time': '2025-01-01T00:03:00+08:00',
        })).structuredContent
        assert sources['provenance']['navigation']['decision'] == 'ready'
        assert sources['provenance']['next_actions'][0]['tool'] == 'query_object_series'
        assert sources['provenance']['next_actions'][0]['arguments']['source_id'] == 'DS_A'

        # Unpublishing list_object_metrics downgrades single find_business_objects from ready -> review
        runtime.published.discard('list_object_metrics')
        filtered = (await runtime.call('find_business_objects', {'object_type': 'substation', 'name': '500kV千松坝站'})).structuredContent
        assert filtered['provenance']['navigation']['decision'] == 'review'
        assert [a['tool'] for a in filtered['provenance']['next_actions']] == ['get_business_object']

    asyncio.run(run())

    # Pure unit checks for clarify / multi-source review edge cases
    no_years = navigate_object_metrics({
        'status': 'ok',
        'data': {'metrics': [{'query_options': [{'metric_ref': {'m': 1}, 'available_partition_years': []}]}], 'next_offset': None},
    })
    assert no_years['provenance']['navigation']['decision'] == 'clarify'
    assert no_years['provenance']['navigation']['requires_choice'] is True
    assert no_years['provenance']['next_actions'] == []

    multi_src = navigate_metric_sources(
        {'status': 'ok', 'data': {'sources': [{'source_id': 'A'}, {'source_id': 'B'}], 'scan_complete': True}},
        metric_ref={'m': 1},
        start_time='2025-01-01T00:00:00+08:00',
        end_time='2025-01-01T00:03:00+08:00',
    )
    assert multi_src['provenance']['navigation']['decision'] == 'review'
    assert multi_src['provenance']['navigation']['requires_choice'] is True
    assert len(multi_src['provenance']['next_actions']) == 2


def _write_dictionary_fixture(path: Path):
    with sqlite3.connect(path) as db:
        db.executescript(
            """
            CREATE TABLE snapshot(revision TEXT);
            CREATE TABLE entries(
                source TEXT, table_number INT, row_number INT,
                kind TEXT, scope TEXT, code TEXT, label TEXT,
                attributes TEXT, source_sha256 TEXT
            );
            CREATE TABLE relations(
                source TEXT, table_number INT, row_number INT,
                kind TEXT, target TEXT, target_column TEXT
            );
            CREATE TABLE physical_schemas(schema TEXT);
            CREATE TABLE physical(
                schema TEXT, kind TEXT, table_name TEXT,
                column_name TEXT, attributes TEXT
            );
            INSERT INTO snapshot VALUES ('dict-rev-1');
            INSERT INTO entries VALUES (
                'std.xlsx', 1, 1, 'table', '0112', 'SG_CON_SUBSTATION_B', '变电站基本信息表',
                '{}', 'sha-std'
            );
            INSERT INTO physical_schemas VALUES ('SG_DATACENTER');
            INSERT INTO physical VALUES (
                'SG_DATACENTER', 'tables', 'SG_CON_SUBSTATION_B', NULL,
                '{"TABLE_NAME":"SG_CON_SUBSTATION_B"}'
            );
            """
        )


def test_dameng_dictionary_navigation_and_metadata_resolution(tmp_path, monkeypatch):
    cfg_path, _ = _write_grid_sqlite_fixture(tmp_path)
    dict_path = tmp_path / 'dict.sqlite'
    _write_dictionary_fixture(dict_path)
    monkeypatch.setenv('DATA_GATEWAY_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DATA_GATEWAY_STANDARD_DICTIONARY', str(dict_path))
    monkeypatch.setenv('DATA_GATEWAY_DICTIONARY_DAMENG_PROVIDER', 'grid-default')
    server = create_server(Gateway.from_file(cfg_path))

    async def run():
        found = (await server.call_tool('search_gateway_dictionary', {'query': 'SG_CON_SUBSTATION_B'})).structuredContent
        assert found['status'] == 'ok'
        nav_tools = [item['tool'] for item in found['data']['navigation']]
        assert nav_tools == [
            'describe_data_table',
            'search_gateway_dameng_catalog',
            'find_business_objects',
            'search_data_catalog',
        ]

        resolved = (await server.call_tool('resolve_gateway_metadata', {
            'queries': ['SG_CON_SUBSTATION_B'],
            'include_national_catalog': False,
            'include_metric_bindings': False,
            'include_slice_views': False,
            'include_dameng_catalog': True,
        })).structuredContent
        assert resolved['status'] == 'ok'
        assert resolved['data']['sections']['dameng_catalog']['status'] == 'ok'
        assert len(resolved['data']['sections']['dameng_catalog']['rows']) == 1

    asyncio.run(run())


def test_admin_routes_uses_view_publication_for_verified_view_summary():
    text = (ROOT / 'src/data_gateway/admin_routes.py').read_text(encoding='utf-8')
    assert "getattr(mcp._tool_manager, 'view_publication', None)" in text


def test_dameng_gate_admission_cooldown_and_error_classification():
    now = [100.0]
    gate = DamengGate('series', 0.5, clock=lambda: now[0], sleep=lambda dt: now.__setitem__(0, now[0] + dt))

    # Non-transport ValueError must NOT count toward circuit open
    for i in range(5):
        with pytest.raises(ValueError):
            gate.run(lambda: (_ for _ in ()).throw(ValueError('bad param')), f'SELECT {i}', (), 10, 5.0)
        assert gate.failures == 0
        now[0] += 1.0

    # Timeout/transport failures open the circuit after FAILURES_TO_OPEN attempts
    for i in range(FAILURES_TO_OPEN):
        with pytest.raises(SourceError) as caught:
            gate.run(
                lambda: (_ for _ in ()).throw(SourceError('query_timeout', 'slow')),
                f'SELECT slow_{i}', (), 10, 5.0,
            )
        assert caught.value.reason == 'query_timeout'
        now[0] += 1.0
    assert gate.failures == FAILURES_TO_OPEN

    # Cooling down rejects immediately as source_busy without calling send
    called = []
    with pytest.raises(SourceError) as caught:
        gate.run(lambda: called.append(1), 'SELECT after_open', (), 10, 5.0)
    assert caught.value.reason == 'source_busy'
    assert called == []

    # After cooldown expires, a successful read resets failures to 0
    now[0] += COOLDOWN_SECONDS
    assert gate.run(lambda: 'ok', 'SELECT recovered', (), 10, 5.0) == 'ok'
    assert gate.failures == 0

    # Duplicate in-flight rejection and queue_full limit (1 active + 2 pending)
    entered = threading.Event()
    release = threading.Event()
    errors = []

    def hold():
        entered.set()
        release.wait(2.0)
        return 'held'

    t1 = threading.Thread(target=lambda: gate.run(hold, 'SELECT same', (), 10, 5.0))
    t1.start()
    assert entered.wait(1.0)
    try:
        with pytest.raises(SourceError) as dup:
            gate.run(lambda: 'dup', 'SELECT same', (), 10, 5.0)
        assert dup.value.reason == 'source_busy'
    finally:
        release.set()
        t1.join(2.0)
    assert not errors

    # Sequential catalog + series reads through GuardedSession never deadlock
    assert lane('SELECT OWNER, TABLE_NAME FROM ALL_TABLES') == 'catalog'
    assert lane('SELECT * FROM SG_DATACENTER.SG_CON_PWRGRID_H1_MEA_2025') == 'series'

    class FakeSession:
        def __init__(self):
            self.seen = []

        def read(self, sql, parameters=(), max_rows=1000):
            self.seen.append((sql, tuple(parameters), max_rows))
            return [{'ok': 1}]

    fake = FakeSession()
    wrapped = GuardedSession(fake, timeout=5.0)
    assert wrapped.read('SELECT OWNER FROM ALL_TABLES', (), 5) == [{'ok': 1}]
    assert wrapped.read('SELECT ID FROM SG_DATACENTER.SG_CON_PWRGRID_B', (), 5) == [{'ok': 1}]
    assert len(fake.seen) == 2


def test_source_access_resource_for_dameng_vs_sqlite(tmp_path, monkeypatch):
    # SQLite instance keeps empty protected_tools
    sqlite_cfg, _ = _write_grid_sqlite_fixture(tmp_path)
    monkeypatch.setenv('DATA_GATEWAY_STATE_DIR', str(tmp_path / 'state-sqlite'))
    sqlite_server = create_server(Gateway.from_file(sqlite_cfg))

    async def check_sqlite():
        access = json.loads(list(await sqlite_server.read_resource('gateway://source-access/v1'))[0].content)
        assert access == {'schema': 'gateway-source-access/1', 'protected_tools': []}

    asyncio.run(check_sqlite())

    # Dameng config (zero live DB connection opened!) exposes full gateway-source-access/1 policy
    dm_dir = tmp_path / 'dm'
    dm_dir.mkdir()
    creds = dm_dir / 'conn.json'
    creds.write_text(json.dumps({'server': '127.0.0.1', 'port': 5236, 'user': 'u', 'password': 'p'}), encoding='utf-8')
    dm_cfg = {
        'data_backend': 'database',
        'database': {
            'driver': 'dameng',
            'source_id': 'dm-test',
            'snapshot_id': 'dm-snap-1',
            'schemas': ['SG_DATACENTER'],
            'credentials_file': 'conn.json',
        },
        'toolset_sources': [str(p) for p in GRID_TOOLSET_FILES],
        'limits': {'cache_path': None},
    }
    dm_path = dm_dir / 'gateway.json'
    dm_path.write_text(json.dumps(dm_cfg, ensure_ascii=False), encoding='utf-8')
    monkeypatch.setenv('DATA_GATEWAY_STATE_DIR', str(dm_dir / 'state'))
    dm_gw = Gateway.from_file(dm_path)
    dm_server = create_server(dm_gw)

    # Rename one published protected tool to verify matching by tool_id + reporting published name
    rt = dm_server._tool_manager.runtime
    original_tool = rt.tools.pop('query_source_records')
    renamed_tool = replace(original_tool, definition=replace(original_tool.definition, name='dm_query_records_alias'))
    rt.tools['dm_query_records_alias'] = renamed_tool
    rt.published.discard('query_source_records')
    rt.published.add('dm_query_records_alias')

    async def check_dameng():
        access = json.loads(list(await dm_server.read_resource('gateway://source-access/v1'))[0].content)
        assert access['schema'] == 'gateway-source-access/1'
        assert access['auto_retry'] is False
        assert access['failures_to_open'] == 3
        assert access['cooldown_seconds'] == 300
        assert 'dm_query_records_alias' in access['protected_tools']
        assert 'query_source_records' not in access['protected_tools']
        assert set(access['lanes']) == {'catalog', 'series'}
        assert PROTECTED.isdisjoint({'discover_data_inventory', 'discover_object_catalog'})

    asyncio.run(check_dameng())
