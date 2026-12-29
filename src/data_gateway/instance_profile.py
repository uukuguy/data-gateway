"""Zero-source-call gateway://instance-profile/v1 resource builder (<= 8 KB)."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import sqlite3
from typing import Any

from .instance_identity import data_source_label, published_data_environment
from .progressive_discovery import canonical
from .provider_access import visible_runtime

MAX_PROFILE_BYTES = 8192
CHINA = timezone(timedelta(hours=8))

_PRIMARY_DOMAIN_CAPABILITIES: dict[str, list[str]] = {
    '0101': ['省网/区域分钟级新能源、负荷与发电时序查询'],
    '0111': ['电厂级有功出力时序与所属电网归属查询'],
    '0112': ['行政省份与调度省网双口径归属查询'],
    '0113': ['换流站与关联直流系统及交流接入电网查询'],
    '0150': ['直流输电系统功率与送受端电网关系查询'],
    '0401': ['断面及交直流成员关联与限额/潮流查询'],
    '1101': ['发电机组有功/无功时序与所属电厂关联查询'],
    '1201': ['交流线路端点厂站关联与潮流查询'],
    '1206': ['直流线路所属直流系统与两端换流站查询'],
    '0160': ['储能单元额定参数与充放电功率时序查询'],
    '1301': ['母线电压与所属厂站查询'],
    '1311': ['主变绕组关联与负荷/功率查询'],
}


def _iso_china(ms: Any) -> str | None:
    if not isinstance(ms, int) or isinstance(ms, bool):
        return None
    return datetime.fromtimestamp(ms / 1000, timezone.utc).astimezone(CHINA).isoformat()


def _national_bus(gateway: Any) -> Any:
    resources = getattr(gateway, '_resources', None)
    if isinstance(resources, dict) and 'epri-national-dispatch-bus' in resources:
        return resources['epri-national-dispatch-bus']
    return getattr(gateway, '_national_bus_provider', None)


@contextmanager
def _national_view(gateway, cfg):
    from epri_national_dispatch_bus.directory_projection import national_catalog_scope
    if cfg.get('offline_catalog_path'):
        from epri_national_dispatch_bus.offline_snapshot import snapshot_view
        with snapshot_view(cfg) as (bus, info):
            revision = info['revision']
            yield bus, revision, national_catalog_scope(cfg, bus, snapshot_revision=revision)
        return
    bus = _national_bus(gateway)
    yield bus, None, national_catalog_scope(cfg, bus)


def national_directory(gateway, *, include_metrics):
    """Project local facts only for the version and provider the client can see."""
    from epri_national_dispatch_bus.directory_projection import baseline_directory_facts
    settings = getattr(getattr(gateway, 'catalog', None), 'settings', None)
    connections = getattr(settings, 'tool_connections', {}) or {}
    cfg = dict(connections.get('epri-national-dispatch-bus', {}))
    with _national_view(gateway, cfg) as (bus, revision, scope):
        facts = baseline_directory_facts(
            bus=bus, source_instance=scope['source_instance'],
            snapshot_revision=revision, include_metrics=include_metrics,
        )
        if bus is None or any(facts.get(key) != value for key, value in scope.items()):
            return {'schema': 'gateway-directory-facts/1', 'object_types': []}
        return facts


def database_catalog_scope(settings: Any, visible: Any) -> dict[str, Any]:
    """Compute deterministic local catalog revision metadata for grid-default with zero DB calls."""
    db_cfg = getattr(settings, 'database', None) if settings is not None else None
    series = list(getattr(settings, 'database_series', None) or []) if settings is not None else []
    schemas = list(getattr(db_cfg, 'schemas', None) or [])
    schema_name = schemas[0] if schemas else 'SG_DATACENTER'
    source_instance = (
        getattr(db_cfg, 'snapshot_id', None)
        or getattr(db_cfg, 'source_id', None)
        or 'none'
    )
    rev_seed = {
        'provider': 'grid-default',
        'source_instance': source_instance,
        'snapshot_id': getattr(db_cfg, 'snapshot_id', None),
        'driver': getattr(db_cfg, 'driver', None),
        'schemas': schemas,
        'series_ids': [m.id for m in series],
        'tools': sorted(visible.published),
    }
    rev_hash = hashlib.sha256(canonical(rev_seed)).hexdigest()
    return {
        'source_instance': source_instance,
        'catalog_revision': f'rev_{rev_hash[:16]}',
        'schema_fingerprint': f'sha256:{rev_hash}',
        'schema_name': schema_name,
    }


def database_directory(gateway: Any, visible: Any) -> dict[str, Any]:
    """Project local directory facts for grid-default without contacting the database."""
    from grid_database.directory_projection import database_directory_facts

    settings = getattr(getattr(gateway, 'catalog', None), 'settings', None)
    scope = database_catalog_scope(settings, visible)
    return database_directory_facts(
        settings=settings,
        published_tools=visible.published,
        source_instance=scope['source_instance'],
        catalog_revision=scope['catalog_revision'],
        schema_fingerprint=scope['schema_fingerprint'],
    )


def _replay_time_coverage(replay_path: str) -> dict[str, Any]:
    db_file = Path(replay_path) / 'atlas.sqlite3'
    if not db_file.is_file():
        return {
            'earliest': None,
            'latest': None,
            'default_timezone': 'Asia/Shanghai',
            'window_semantics': 'left_closed_right_open',
            'common_sample_seconds': [60, 900, 3600],
            'coverage_basis': 'offline_replay_index_missing',
        }
    con = sqlite3.connect(db_file.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)
    try:
        lo, hi = con.execute('SELECT MIN(lo), MAX(hi) FROM windows').fetchone()
        steps = [r[0] * 60 for r in con.execute('SELECT DISTINCT step FROM windows ORDER BY step') if isinstance(r[0], int) and r[0] > 0]
    finally:
        con.close()
    return {
        'earliest': _iso_china(lo),
        'latest': _iso_china(hi),
        'default_timezone': 'Asia/Shanghai',
        'window_semantics': 'left_closed_right_open',
        'common_sample_seconds': steps or [60],
        'coverage_basis': 'offline_replay_index',
    }


def _local_table_counts(bus: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    if bus is None or not hasattr(bus, 'directory_catalog'):
        return counts
    try:
        catalog = bus.directory_catalog()
        if hasattr(catalog, 'db'):
            with catalog.db() as db:
                for key, expected in db.execute(
                    "SELECT key, expected FROM targets WHERE key LIKE 'model:%' AND expected IS NOT NULL"
                ):
                    counts[key.removeprefix('model:').upper()] = int(expected)
    except Exception:
        pass
    return counts


def _national_entity_domains(bus: Any) -> list[dict[str, Any]]:
    from epri_national_dispatch_bus.directory_projection import CODE_TO_SLUG, CORE_TABLES

    counts = _local_table_counts(bus)
    domains: list[dict[str, Any]] = []
    for table, meta in CORE_TABLES.items():
        code = meta['object_type']
        if code not in _PRIMARY_DOMAIN_CAPABILITIES:
            continue
        slug = CODE_TO_SLUG.get(code, code)
        entry: dict[str, Any] = {
            'object_type': slug,
            'object_code': code,
            'label': meta['label'],
            'source_table': table,
            'primary_capabilities': _PRIMARY_DOMAIN_CAPABILITIES[code],
        }
        if table in counts:
            entry['approx_count'] = counts[table]
        domains.append(entry)
    return domains


def _visible_providers(visible: Any) -> list[str]:
    seen: list[str] = []
    for name in sorted(visible.published):
        tool = visible.tools.get(name)
        pid = (getattr(tool, 'provider_metadata', None) or {}).get('provider_id')
        if pid and pid not in seen:
            seen.append(pid)
    return seen


def _build_verified_view_summary(verified_view_summary_fn: Any) -> dict[str, Any]:
    if not callable(verified_view_summary_fn):
        return {'total_views': 0, 'coverage_by_entity': []}
    try:
        raw = verified_view_summary_fn()
        summary = raw[0] if isinstance(raw, tuple) else raw
        if not isinstance(summary, dict):
            return {'total_views': 0, 'coverage_by_entity': []}
        return {
            'total_views': int(summary.get('total_verified', 0)),
            'coverage_by_entity': list(summary.get('coverage_by_entity') or []),
        }
    except Exception:
        return {'total_views': 0, 'coverage_by_entity': []}


def build_instance_profile(
    *,
    gateway: Any,
    runtime: Any,
    identity: dict[str, Any],
    verified_view_summary_fn: Any = None,
) -> dict[str, Any]:
    """Build gateway-instance-profile/1 strictly within MAX_PROFILE_BYTES (8 KB)."""
    visible = visible_runtime(runtime)
    providers = _visible_providers(visible)
    primary_provider = (
        'epri-national-dispatch-bus'
        if 'epri-national-dispatch-bus' in providers
        else (providers[0] if providers else None)
    )
    settings = getattr(getattr(gateway, 'catalog', None), 'settings', None)
    conn_map = getattr(settings, 'tool_connections', {}) or {}
    data_env = published_data_environment(visible)
    source_label = data_source_label(settings, visible)['label'] if settings is not None else (primary_provider or '未发布')

    if primary_provider == 'epri-national-dispatch-bus':
        from epri_national_dispatch_bus.source import BridgeError
        from epri_national_dispatch_bus.unit_conventions import instance_unit_conventions

        cfg = dict(conn_map.get('epri-national-dispatch-bus', {}))
        try:
            with _national_view(gateway, cfg) as (bus, revision, scope):
                source_instance = scope['source_instance']
                catalog_revision = scope['catalog_revision']
                schema_fingerprint = scope['schema_fingerprint']
                entity_domains = _national_entity_domains(None if revision else bus)
        except BridgeError as exc:
            # Do not advertise the configured pin or a substitute source as observed.
            return {'schema': 'gateway-instance-profile/1', 'status': 'unavailable',
                    'reason': exc.reason}
        replay_path = cfg.get('private_replay_path')
        metadata_only = cfg.get('metadata_only') is True
        if replay_path:
            data_env = 'private_offline_replay'
            summary = '国调历史量测私有离线回放（SG-D5000）'
            time_coverage = _replay_time_coverage(replay_path)
        elif metadata_only:
            data_env = 'offline_snapshot'
            summary = '国调离线目录快照（仅元数据与口径导航，无源库量测）'
            time_coverage = {
                'earliest': None,
                'latest': None,
                'default_timezone': 'Asia/Shanghai',
                'window_semantics': 'left_closed_right_open',
                'common_sample_seconds': [60, 900, 3600],
                'coverage_basis': 'metadata_only_snapshot',
            }
        else:
            data_env = data_env or 'live_production'
            summary = '国调总线生产只读接入（SG-D5000）'
            time_coverage = {
                'earliest': None,
                'latest': None,
                'default_timezone': 'Asia/Shanghai',
                'window_semantics': 'left_closed_right_open',
                'common_sample_seconds': [60, 900, 3600],
                'coverage_basis': 'live_window_verified_per_query',
            }
        unit_conventions = instance_unit_conventions()
    elif primary_provider == 'grid-default':
        from grid_database.directory_projection import (
            database_entity_domains,
            database_unit_conventions,
        )

        db_cfg = getattr(settings, 'database', None) if settings is not None else None
        series = list(getattr(settings, 'database_series', None) or []) if settings is not None else []
        scope = database_catalog_scope(settings, visible)
        source_instance = scope['source_instance']
        catalog_revision = scope['catalog_revision']
        schema_fingerprint = scope['schema_fingerprint']
        schema_name = scope['schema_name']
        driver = getattr(db_cfg, 'driver', None)
        if driver == 'dameng':
            if '达梦' in source_label and schema_name in source_label:
                summary = source_label
            else:
                summary = f'{source_label}（达梦只读库，schema={schema_name}）'
        elif driver == 'sqlite':
            summary = source_label if 'SQLite' in source_label else f'{source_label}（SQLite 只读库）'
        else:
            summary = source_label
        steps = sorted({int(m.sample_seconds) for m in series if getattr(m, 'sample_seconds', None)})
        time_coverage = {
            'earliest': None,
            'latest': None,
            'default_timezone': 'Asia/Shanghai',
            'window_semantics': 'left_closed_right_open',
            'common_sample_seconds': steps or [60, 900, 3600],
            'coverage_basis': 'database_partition_verified_per_query',
        }
        unit_conventions = database_unit_conventions()
        entity_domains = database_entity_domains(schema=schema_name, database_series=series)
    else:
        db_cfg = getattr(settings, 'database', None) if settings is not None else None
        snap_id = getattr(db_cfg, 'snapshot_id', None) or getattr(db_cfg, 'source_id', None) or 'none'
        source_instance = snap_id
        rev_seed = {
            'provider': primary_provider,
            'source_instance': source_instance,
            'snapshot_id': snap_id,
            'tools': sorted(visible.published),
        }
        rev_hash = hashlib.sha256(canonical(rev_seed)).hexdigest()
        catalog_revision = f'rev_{rev_hash[:16]}'
        schema_fingerprint = f'sha256:{rev_hash}'
        summary = source_label
        time_coverage = {
            'earliest': None,
            'latest': None,
            'default_timezone': 'Asia/Shanghai',
            'window_semantics': 'left_closed_right_open',
            'common_sample_seconds': [60, 900, 3600],
            'coverage_basis': 'database_partition_verified_per_query',
        }
        unit_conventions = []
        entity_domains = []

    profile: dict[str, Any] = {
        'schema': 'gateway-instance-profile/1',
        'instance_id': identity['instance_id'],
        'instance_name': identity['instance_name'],
        'active_source': primary_provider,
        'provider_id': primary_provider,
        'source_instance': source_instance,
        'data_environment': data_env,
        'catalog_revision': catalog_revision,
        'schema_fingerprint': schema_fingerprint,
        'data_source_summary': summary,
        'time_coverage': time_coverage,
        'unit_conventions': unit_conventions,
        'entity_domains': entity_domains,
        'verified_view_summary': _build_verified_view_summary(verified_view_summary_fn),
    }

    while len(canonical(profile)) > MAX_PROFILE_BYTES:
        if len(profile['entity_domains']) > 1:
            profile['entity_domains'].pop()
        elif len(profile['verified_view_summary'].get('coverage_by_entity', [])) > 1:
            profile['verified_view_summary']['coverage_by_entity'].pop()
        elif len(profile['unit_conventions']) > 1:
            profile['unit_conventions'].pop()
        else:
            break
    return profile
