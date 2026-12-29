"""Zero-source-call projection of grid-database metadata to gateway contracts.

This module intentionally imports only the standard library and static domain
definitions from ``grid_database.domain.business``. It must never open a
database connection or touch ``backend._catalog()``.
"""
from __future__ import annotations

from typing import Any

from .domain.business import OBJECTS

SCHEMA = 'gateway-directory-facts/1'

# Only SG-D5000 object type codes verified in the repository.
VERIFIED_OBJECT_CODES: dict[str, str] = {
    'grid': '0101',
    'plant': '0111',
    'substation': '0112',
    'storage_unit': '0160',
    'section': '0401',
    'generator': '1101',
    'line': '1201',
    'line_end': '1210',
    'busbar': '1301',
    'transformer': '1311',
    'winding': '1312',
}

_PRIMARY_DOMAIN_CAPABILITIES: dict[str, list[str]] = {
    'grid': ['省网/区域电网对象定位与运行量测时序查询'],
    'plant': ['电厂级对象检索、所属电网关系与出力时序查询'],
    'substation': ['变电站对象定位、行政区与调度省网归属查询'],
    'section': ['输电断面定义、所属电网与通道成员查询'],
    'generator': ['发电机组对象检索、所属厂站与出力时序查询'],
    'line': ['交流线路端点厂站关系与通道查询'],
    'transformer': ['主变压器对象检索与所属厂站关联查询'],
    'winding': ['变压器绕组关联与量测时序查询'],
    'busbar': ['母线设备对象检索与所属厂站关联查询'],
    'storage_unit': ['储能单元对象检索与充放电量测时序查询'],
    'feeder': ['配网馈线对象检索、所属电网与停电事件查询'],
    'weather_station': ['气象站与电网关联定位及实况/日统计查询'],
}

_SERIES_TOOLS = frozenset({
    'list_object_metrics',
    'query_object_series',
    'query_database_series',
    'discover_metric_sources',
})


def database_unit_conventions() -> list[dict[str, str]]:
    """Compact domain unit conventions for gateway://instance-profile/v1."""
    return [
        {
            'domain': 'active_power',
            'default_unit': 'MW',
            'note': '达梦指标优先经 list_object_metrics 读取 SG_DIC_MEASTYPE.DIMENSION 声明单位；未声明时参考 SG-D5000 行业缺省 MW',
        },
        {
            'domain': 'reactive_power',
            'default_unit': 'MVar',
            'note': '声明单位优先（SG_DIC_MEASTYPE.DIMENSION）；未声明时无功功率行业缺省 MVar',
        },
        {
            'domain': 'apparent_power',
            'default_unit': 'MVA',
            'note': '声明单位优先（SG_DIC_MEASTYPE.DIMENSION）；未声明时视在功率行业缺省 MVA',
        },
        {
            'domain': 'voltage',
            'default_unit': 'kV',
            'note': '声明单位优先（SG_DIC_MEASTYPE.DIMENSION）；未声明时电压行业缺省 kV',
        },
        {
            'domain': 'current',
            'default_unit': 'kA',
            'note': '声明单位优先（SG_DIC_MEASTYPE.DIMENSION）；未声明时电流行业缺省 kA',
        },
        {
            'domain': 'frequency',
            'default_unit': 'Hz',
            'note': '声明单位优先（SG_DIC_MEASTYPE.DIMENSION）；未声明时系统频率行业缺省 Hz',
        },
        {
            'domain': 'energy',
            'default_unit': 'MWh',
            'note': '声明单位优先（SG_DIC_MEASTYPE.DIMENSION）；未声明时电量行业缺省 MWh',
        },
    ]


def _matching_series_ids(slug: str, table_name: str, database_series: Any) -> list[str]:
    code = VERIFIED_OBJECT_CODES.get(slug)
    suffix = f'.{table_name}'.upper()
    matched: list[str] = []
    for mapping in database_series or ():
        mapping_id = getattr(mapping, 'id', None)
        if not mapping_id:
            continue
        object_table = (getattr(mapping, 'object_table', None) or '').upper()
        object_type = getattr(mapping, 'object_type', None)
        if (object_table and (object_table == table_name.upper() or object_table.endswith(suffix))) or (
            code is not None and object_type == code
        ):
            if mapping_id not in matched:
                matched.append(mapping_id)
    return matched


def database_entity_domains(
    *,
    schema: str = 'SG_DATACENTER',
    database_series: Any = (),
) -> list[dict[str, Any]]:
    """Build compact entity_domains entries for gateway://instance-profile/v1."""
    domains: list[dict[str, Any]] = []
    for slug, capabilities in _PRIMARY_DOMAIN_CAPABILITIES.items():
        label, table_name, _relations = OBJECTS[slug]
        entry: dict[str, Any] = {
            'object_type': slug,
            'label': label,
            'source_table': f'{schema}.{table_name}',
            'primary_capabilities': list(capabilities),
        }
        code = VERIFIED_OBJECT_CODES.get(slug)
        if code is not None:
            entry['object_code'] = code
        series_ids = _matching_series_ids(slug, table_name, database_series)
        if series_ids:
            entry['configured_series_mappings'] = series_ids
        domains.append(entry)
    return domains


def database_directory_facts(
    *,
    settings: Any = None,
    published_tools: Any = frozenset(),
    source_instance: str | None = None,
    catalog_revision: str | None = None,
    schema_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Project static grid-database object definitions and configured series mappings."""
    db_cfg = getattr(settings, 'database', None) if settings is not None else None
    schemas = list(getattr(db_cfg, 'schemas', None) or [])
    schema = schemas[0] if schemas else 'SG_DATACENTER'
    instance = (
        source_instance
        or getattr(db_cfg, 'snapshot_id', None)
        or getattr(db_cfg, 'source_id', None)
        or 'grid-default'
    )

    object_types: list[dict[str, Any]] = []
    for slug, (label, table_name, relations) in OBJECTS.items():
        entry: dict[str, Any] = {
            'object_type': slug,
            'label': label,
            'source_table': f'{schema}.{table_name}',
            'identity_fields': ['ID', 'NAME'],
            'relations': [
                {
                    'relation': rel_name,
                    'source_field': field,
                    'target_object_types': list(targets),
                }
                for rel_name, field, targets in relations
            ],
        }
        code = VERIFIED_OBJECT_CODES.get(slug)
        if code is not None:
            entry['object_code'] = code
        object_types.append(entry)

    out: dict[str, Any] = {
        'schema': SCHEMA,
        'provider_id': 'grid-default',
        'source_instance': instance,
        'object_types': object_types,
    }
    if catalog_revision is not None:
        out['catalog_revision'] = catalog_revision
    if schema_fingerprint is not None:
        out['schema_fingerprint'] = schema_fingerprint

    series = list(getattr(settings, 'database_series', None) or []) if settings is not None else []
    published = set(published_tools or ())
    if series and (not published or (_SERIES_TOOLS & published)):
        out['series_mappings'] = [
            {
                'mapping_id': m.id,
                'object_table': m.object_table,
                'object_type': m.object_type,
                'table_pattern': m.table_pattern,
                'sample_seconds': m.sample_seconds,
                'bucket_seconds': m.bucket_seconds,
            }
            for m in series
        ]
    return out
