"""Grid industry-default unit conventions for epri-national-dispatch-bus.

This module is self-contained and intentionally independent of SQLite / grid-database.
"""
from __future__ import annotations

import re
from typing import Any

# Standard D5000 / State Grid MEAS_TYPE code -> industry unit.
MEAS_TYPE_DEFAULT_UNITS: dict[str, str] = {
    '1001': 'Hz',
    '1002': '℃',
    '1003': '%',
    '1004': 'Pa',
    '1005': 'rpm',
    '1006': 'm',
    '1007': 'p.u.',
    '1008': 'm3/s',
    '1009': 'm/s',
    '1010': '方位',
    '1011': 'Lux',
    '1012': 'mm',
    '1013': 'W/m2',
    '1014': 'MW',
    '1015': 'm3/s',
    '1016': 'm3/s',
    '1017': 'm3/s',
    '1018': 'MW',
    '1019': '%',
    '1020': 'MW',
    '1021': '万m3',
    '1022': 'MWh',
    '1023': '%',
    '1024': '%',
    '2001': 'MW',
    '2002': 'MVar',
    '2003': 'MVA',
    '2004': '1',
    '2005': 'MW',
    '2006': '%',
    '2020': 'MW',
    '2021': 'MW',
    '2022': 'MW',
    '2023': 'MW',
    '2024': 'MW',
    '2025': 'MW',
    '2026': 'MW',
    '2027': 'MW',
    '2028': 'MW',
    '2029': 'MW',
    '2030': 'MVar',
    '2032': 'MW',
    '2033': 'MW',
    '2034': 'MW',
    '2035': 'MW',
    '2101': 'MW',
    '2102': 'MW',
    '2107': 'MW',
    '2108': 'MW',
    '2109': 'MW',
    '2112': 'MW',
    '2113': 'MW',
    '2114': 'MW',
    '2115': 'MW',
    '2116': 'MW',
    '2117': 'MWh',
    '2120': 'MWh',
    '2131': '元/MWh',
    '2132': 'MWh',
    '2133': '元/MWh',
    '2134': 'MWh',
    '2135': '元/MWh',
    '2140': 'MW',
    '2141': 'MW',
    '2142': 'MW',
    '2143': 'MWh',
    '2144': 'MWh',
    '2145': 'MWh',
    '2146': 'MW',
    '2147': '元/MWh',
    '2149': 'MWh',
    '2150': 'MW',
    '2151': '元/MWh',
    '2153': 'MW',
    '2154': 'MW',
    '2155': 'MW',
    '2156': '元/MW',
    '2157': '元/MW',
    '2158': 'MW',
    '2159': '元/MW',
    '2160': '元/MW',
    '2161': 'MW',
    '2162': 'MW',
    '2163': 'MW',
    '2164': '元/MW',
    '2165': 'MW',
    '2166': '元/MW',
    '2167': '元/MWh',
    '2201': 'kV',
    '2202': 'kV',
    '2203': 'kV',
    '2204': 'kV',
    '2205': 'kV',
    '2206': 'kV',
    '2207': 'kV',
    '2213': 'kV',
    '2214': 'kV',
    '2215': 'kV',
    '2401': 'kA',
    '2402': 'kA',
    '2403': 'kA',
    '2404': 'kA',
    '2405': 'kA',
    '3001': 'kWh',
    '3002': 'kvarh',
    '3003': 'kWh',
    '3004': 'kWh',
    '3005': 'kvarh',
    '3006': 'kvarh',
    '3007': 'kWh',
    '3008': 'kWh',
    '3009': 'kvarh',
    '3010': 'kvarh',
    '4001': 'rad',
    '4002': 'rad',
    '4003': 'rad',
    '4004': 'rad',
    '4005': 'rad',
    '4006': 'rad',
    '5004': '%',
    '6001': 'MW',
    '6002': 'MW',
    '6003': '台',
    '6012': 'MW',
    '6015': '台',
    '6016': '%',
    '6017': '1',
    '6018': 'min',
    '6020': '个',
    '6021': '%',
    '6023': '1',
    '6024': 'MW',
    '6025': 'MW',
    '6026': 'MW',
    '6027': 'MWh',
    '6028': 'MW',
    '6029': 'MW',
    '6030': 'MW',
    '6031': 'MW',
    '6032': 'MW',
    '6033': 'MW',
    '6034': 'MW',
    '6035': 'MW',
    '7006': 'MW',
    '7007': 'MW',
    '7008': 'MW',
    '7009': 'MW',
    '7010': 'MW',
    '7011': 'MW',
    '7012': 'MW',
    '7013': 'MW',
    '7014': 'MW',
    '7015': 'MW',
    '7016': 'MW',
    '7017': 'MW',
    '7018': 'MW',
    '7019': 'MW',
    '7020': 'MW',
    '7021': 'MW',
    '7022': '万吨',
    '7023': 'MW',
    '7119': 'MW',
    '7122': 'MW',
    '7123': 'MW',
    '7124': 'MW',
    '7125': 'MW',
    '7151': 'MW',
    '8242': '%',
    '8307': 'MW',
    '8308': 'MW',
    '8309': 'MW',
    '8310': 'MW',
    '8311': 'MW',
    '8312': 'MW',
    '8330': 'MW',
    '8332': 'MWh',
    '8359': 'MW',
}

_KEYWORD_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (('电价', '价差', '价格'), '元/MWh'),
    (('无功电量', 'kvarh'), 'kvarh'),
    (('电量', '蓄能值', '发电量', '用电量'), 'MWh'),
    (('无功',), 'MVar'),
    (('视在',), 'MVA'),
    (('电压',), 'kV'),
    (('电流',), 'kA'),
    (('频率',), 'Hz'),
    (('相角', '功角'), 'rad'),
    (('荷电状态', '负载率', '负荷率', '蓄能率', '占比', '百分比', '比重', '短路比', '比率', '在线率', '密通率'), '%'),
    (('气温', '温度'), '℃'),
    (('风速',), 'm/s'),
    (('湿度',), '%'),
    (('降雨', '降水量', '雨量'), 'mm'),
    (('辐照',), 'W/m2'),
    (('水位', '水头'), 'm'),
    (('流量',), 'm3/s'),
    (('水量', '库容'), '万m3'),
    (('台数',), '台'),
    (('数量', '线路数'), '个'),
    (('是/否', '功率因数', '健康状态', '运行状态', '状态', '档位'), '1'),
    (('有功', '出力', '负荷', '限额', '发受电', '发受', '功率', '备用', '容量', '调节能力', '供电能力', '顶峰能力', '电力', '计划基准值', '压降值', '计划目标值', '计划'), 'MW'),
)


def _clean_text(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text or text.lower() == 'unknown':
        return None
    return text


def _infer_unit_from_text(text: str) -> str | None:
    if not text:
        return None
    for keywords, unit in _KEYWORD_RULES:
        if any(kw in text for kw in keywords):
            return unit
    return None


def resolve_metric_unit(
    metric_rows: list[dict[str, Any]] | dict[str, Any] | None = None,
    *,
    metric_id: Any = None,
    meas_type: Any = None,
    name: Any = None,
    descr: Any = None,
    declared_unit: Any = None,
    default_fallback: str = 'MW',
) -> dict[str, Any]:
    """Resolve an authoritative unit for a national-bus metric without ever returning unknown."""
    rows = [metric_rows] if isinstance(metric_rows, dict) else list(metric_rows or [])
    row = next((r for r in rows if isinstance(r, dict)), {})
    declared = _clean_text(declared_unit or row.get('UNIT') or row.get('unit') or row.get('DIMENSION'))
    if declared:
        return {
            'unit': declared,
            'declared': declared,
            'domain_default': declared,
            'basis': 'source_declared',
        }

    mid = _clean_text(metric_id or row.get('MEAS_ID') or row.get('metric_id'))
    mtype = _clean_text(meas_type or row.get('MEAS_TYPE'))
    if mtype and mtype in MEAS_TYPE_DEFAULT_UNITS:
        inferred = MEAS_TYPE_DEFAULT_UNITS[mtype]
        return {
            'unit': inferred,
            'declared': None,
            'domain_default': inferred,
            'basis': 'grid_industry_default',
        }
    if mid and re.fullmatch(r'[0-9]{8}', mid):
        suffix = mid[-4:]
        if suffix in MEAS_TYPE_DEFAULT_UNITS:
            inferred = MEAS_TYPE_DEFAULT_UNITS[suffix]
            return {
                'unit': inferred,
                'declared': None,
                'domain_default': inferred,
                'basis': 'grid_industry_default',
            }

    text = ' '.join(
        part
        for part in (
            _clean_text(name),
            _clean_text(descr),
            _clean_text(row.get('NAME_CHN')),
            _clean_text(row.get('DESCR')),
            _clean_text(row.get('name')),
        )
        if part
    )
    by_text = _infer_unit_from_text(text)
    if by_text:
        return {
            'unit': by_text,
            'declared': None,
            'domain_default': by_text,
            'basis': 'grid_industry_default',
        }

    fallback = _clean_text(default_fallback) or 'MW'
    return {
        'unit': fallback,
        'declared': None,
        'domain_default': fallback,
        'basis': 'grid_industry_default',
    }


def unit_convention_note(resolved: dict[str, Any]) -> dict[str, Any]:
    """Return the compact provenance.semantic_notes.unit_convention object."""
    return {
        'declared': resolved.get('declared'),
        'domain_default': resolved['domain_default'],
        'basis': resolved['basis'],
    }


def instance_unit_conventions() -> list[dict[str, str]]:
    """Compact domain unit conventions for gateway://instance-profile/v1."""
    return [
        {
            'domain': 'active_power',
            'default_unit': 'MW',
            'note': '源接口未显式返回单位字段时，国调有功功率、负荷、新能源出力及断面限额按 MW 解释',
        },
        {
            'domain': 'reactive_power',
            'default_unit': 'MVar',
            'note': '国调无功功率常规量纲为 MVar',
        },
        {
            'domain': 'apparent_power',
            'default_unit': 'MVA',
            'note': '视在功率常规量纲为 MVA',
        },
        {
            'domain': 'voltage',
            'default_unit': 'kV',
            'note': '母线与线路电压常规量纲为 kV',
        },
        {
            'domain': 'current',
            'default_unit': 'kA',
            'note': '支路与设备电流常规量纲为 kA',
        },
        {
            'domain': 'frequency',
            'default_unit': 'Hz',
            'note': '系统频率常规量纲为 Hz',
        },
        {
            'domain': 'energy',
            'default_unit': 'MWh',
            'note': '发电量、用电量与交易电量常规量纲为 MWh',
        },
    ]
