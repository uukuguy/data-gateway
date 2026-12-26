"""Provider-owned projection to the gateway-directory-facts/1 Data Map contract."""
from __future__ import annotations

import json
from typing import Any

from .catalog_taxonomy import LABELS as CATEGORY_LABELS

SCHEMA = 'gateway-directory-facts/1'
MAX_OBJECT_ROWS = 25
_MAX_ATTRS = 16
_MAX_ATTR_TEXT = 200
_SUFFIXES = ('基本信息表', '基本信息', '信息表')


def _rel(relation: str, source_field: str, *target_types: str) -> dict[str, Any]:
    return {
        'relation': relation,
        'source_field': source_field,
        'target_object_types': list(target_types),
    }


CORE_TABLES: dict[str, dict[str, Any]] = {
    'SG_CON_PWRGRID_B': {
        'object_type': '0101',
        'label': '电网',
        'description': '电网基本信息',
        'relations': [_rel('parent_grid', 'PARENT_ID', '0101')],
    },
    'SG_CON_PLANT_B': {
        'object_type': '0111',
        'label': '电厂',
        'description': '发电厂基本信息',
        'relations': [_rel('connected_grid', 'CONNECTIVE_PG_ID', '0101')],
    },
    'SG_CON_SUBSTATION_B': {
        'object_type': '0112',
        'label': '变电站',
        'description': '变电站基本信息',
        'relations': [_rel('grid', 'PG_ID', '0101')],
    },
    'SG_CON_CONVERSUBSTATION_B': {
        'object_type': '0113',
        'label': '换流站',
        'description': '换流站基本信息',
        'relations': [_rel('dc_system', 'HVDCSYS_ID', '0150'), _rel('grid', 'PG_ID', '0101')],
    },
    'SG_CON_HVDCSYS_B': {
        'object_type': '0150',
        'label': '直流系统',
        'description': '直流输电系统',
        'relations': [_rel('grid', 'PG_ID', '0101'), _rel('sending_grid', 'SEND_PG', '0101'),
                      _rel('receiving_grid', 'RECEIVE_PG', '0101')],
    },
    'SG_CON_CONVERTER_B': {
        'object_type': '0154',
        'label': '换流器',
        'description': '换流器基本信息',
        'relations': [_rel('station', 'ST_ID', '0113'), _rel('dc_pole', 'DCPOLE_ID', '0153'), _rel('pole_system', 'POLE_ID', '0151')],
    },
    'SG_CON_SECTION_B': {
        'object_type': '0401',
        'label': '断面',
        'description': '断面基本信息',
        'relations': [_rel('grid', 'GRID_ID', '0101')],
    },
    'SG_DEV_GENERATOR_B': {
        'object_type': '1101',
        'label': '发电机',
        'description': '发电机基本信息',
        'relations': [_rel('station', 'ST_ID', '0111')],
    },
    'SG_DEV_ACLINE_B': {
        'object_type': '1201',
        'label': '交流线路',
        'description': '交流线路基本信息',
        'relations': [
            _rel('grid', 'GRID_ID', '0101'),
            _rel('start_station', 'START_ST_ID', '0111', '0112'),
            _rel('end_station', 'END_ST_ID', '0111', '0112'),
            _rel('start_tower', 'START_TOWER_ID', '1209'), _rel('end_tower', 'END_TOWER_ID', '1209'),
        ],
    },
    'SG_DEV_BUSBAR_B': {
        'object_type': '1301',
        'label': '母线',
        'description': '母线基本信息',
        'relations': [_rel('station', 'ST_ID', '0111', '0112')],
    },
    'SG_DEV_PWRTRANSFM_B': {
        'object_type': '1311',
        'label': '变压器',
        'description': '变压器基本信息',
        'relations': [_rel('station', 'ST_ID', '0111', '0112')],
    },
    'SG_DEV_TRANSFMWD_B': {
        'object_type': '1312',
        'label': '变压器绕组',
        'description': '变压器绕组基本信息',
        'relations': [
            _rel('transformer', 'TRANSFM_ID', '1311'),
            _rel('station', 'ST_ID', '0111', '0112'),
        ],
    },
    'SG_DEV_ACLINEEND_B': {
        'object_type': '1210', 'label': '交流线端', 'description': '交流线路端点',
        'relations': [_rel('line', 'LINE_ID', '1201'), _rel('station', 'ST_ID', '0111', '0112')],
    },
    'SG_DEV_ACLINESEG_B': {
        'object_type': '1202', 'label': '交流线路段', 'description': '交流线路段基本信息',
        'relations': [_rel('line', 'GRID_ID', '1201')],
    },
    'SG_DEV_DCLINE_B': {
        'object_type': '1206', 'label': '直流线路', 'description': '直流线路基本信息',
        'relations': [
            _rel('grid', 'GRID_ID', '0101'), _rel('dc_system', 'DCSYSTEM_ID', '0150'),
            _rel('pole_system', 'HVDCPOLESYS_ID', '0151'),
            _rel('start_station', 'START_ST_ID', '0113'), _rel('end_station', 'END_ST_ID', '0113'),
            _rel('start_tower', 'START_TOWER_ID', '1209'), _rel('end_tower', 'END_TOWER_ID', '1209'),
        ],
    },
    'SG_DEV_DCLINEEND_B': {
        'object_type': '1211', 'label': '直流线端', 'description': '直流线路端点',
        'relations': [_rel('line', 'LINE_ID', '1206'), _rel('station', 'ST_ID', '0113')],
    },
    'SG_CON_HVDCPOLESYS_B': {
        'object_type': '0151', 'label': '直流极系统', 'description': '直流极系统基本信息',
        'relations': [_rel('station', 'CONVERSUBSTATION_ID', '0113'), _rel('dc_system', 'HVDC_SYS_ID', '0150')],
    },
    'SG_CON_DCPOLE_B': {
        'object_type': '0153', 'label': '直流极', 'description': '直流极基本信息',
        'relations': [_rel('station', 'ST_ID', '0113'), _rel('pole_system', 'SYS_ID', '0151')],
    },
    'SG_DEV_CONTRANSFM_B': {
        'object_type': '1315', 'label': '换流变压器', 'description': '换流变压器基本信息',
        'relations': [_rel('converter', 'CONVERTER_ID', '0154'), _rel('station', 'ST_ID', '0113')],
    },
    'SG_DEV_CONTRANSFMWD_B': {
        'object_type': '1316', 'label': '换流变压器绕组', 'description': '换流变压器绕组基本信息',
        'relations': [_rel('transformer', 'CONTRANSFM_ID', '1315'), _rel('station', 'ST_ID', '0113')],
    },
    'SG_CON_BAY_B': {
        'object_type': '0121', 'label': '间隔', 'description': '间隔基本信息',
        'relations': [_rel('station', 'SUBSTATION_ID', '0112')],
    },
    'SG_CON_ESUNIT_B': {
        'object_type': '0160', 'label': '储能单元', 'description': '储能单元基本信息',
        'relations': [_rel('station', 'ST_ID', '0111'), _rel('storage_group', 'EESUNITG_ID', '0165')],
    },
    'SG_CON_EESUNITG_B': {
        'object_type': '0165', 'label': '储能单元组', 'description': '储能单元组基本信息',
        'relations': [_rel('station', 'ST_ID', '0111')],
    },
    'SG_CON_CONTROLAREA_B': {
        'object_type': '0402', 'label': '控制区', 'description': '控制区基本信息',
        'relations': [_rel('parent_control_area', 'PARENT_ID', '0402'), _rel('grid', 'PG_ID', '0101')],
    },
    'SG_CON_CONNECTIONLINE_B': {
        'object_type': '0403', 'label': '联络线', 'description': '联络线基本信息',
        'relations': [_rel('first_grid', 'PG1', '0101'), _rel('last_grid', 'PG2', '0101')],
    },
    'SG_CON_LOAD_B': {
        'object_type': '0408', 'label': '负荷', 'description': '负荷基本信息',
        'relations': [_rel('station', 'ST_ID', '0111', '0112')],
    },
    'SG_CON_MKT_B': {
        'object_type': '0416', 'label': '现货市场', 'description': '现货市场基本信息',
        'relations': [_rel('parent_region', 'PARENT_ID', '0416')],
    },
    'SG_CON_TNODE_B': {
        'object_type': '0419', 'label': 'T接点', 'description': 'T接点基本信息',
        'relations': [_rel('line', 'LINE_ID', '1201', '1204')],
    },
    'SG_CON_CPSMNODE_B': {
        'object_type': '0421', 'label': '省间现货交易节点', 'description': '省间现货交易节点基本信息',
        'relations': [_rel('grid', 'PG_ID', '0101')],
    },
    'SG_CON_ORDERLYPOWER_B': {
        'object_type': '0423', 'label': '有序用电', 'description': '有序用电基本信息',
        'relations': [_rel('grid', 'GRID_ID', '0101')],
    },
    'SG_CON_DCCONTROLAREA_B': {
        'object_type': '0457', 'label': '直流控制区', 'description': '直流控制区基本信息',
        'relations': [_rel('parent_control_area', 'PARENT_ID', '0457'), _rel('grid', 'PG_ID', '0101')],
    },
    'SG_DEV_INVERTER_B': {
        'object_type': '1104', 'label': '光伏逆变器', 'description': '光伏逆变器基本信息',
        'relations': [_rel('station', 'ST_ID', '0111')],
    },
    'SG_DEV_CONVERGENCELINE_B': {
        'object_type': '1108', 'label': '汇集线', 'description': '汇集线基本信息',
        'relations': [_rel('station', 'PLANT_ID', '0111')],
    },
    'SG_DEV_TNODE_B': {
        'object_type': '1203', 'label': 'T接点', 'description': 'T接点基本信息',
        'relations': [_rel('line', 'LINE_ID', '1201', '1204')],
    },
    'SG_DEV_TLINE_B': {
        'object_type': '1204', 'label': 'T接线路', 'description': 'T接线路基本信息',
        'relations': [_rel('grid', 'GRID_ID', '0101'), _rel('start_station', 'START_ST_ID', '0112'), _rel('tap_node', 'TNODE_ID', '1203'), _rel('end_node', 'END_NODE_ID', '0419')],
    },
    'SG_DEV_TOWER_B': {
        'object_type': '1209', 'label': '杆塔', 'description': '杆塔基本信息',
        'relations': [],
    },
    'SG_DEV_TLINEEND_B': {
        'object_type': '1212', 'label': 'T接线端', 'description': 'T接线端基本信息',
        'relations': [_rel('line', 'LINE_ID', '1204'), _rel('station', 'ST_ID', '0112')],
    },
    'SG_DEV_ALACLINE_B': {
        'object_type': '1213', 'label': '单端线路', 'description': '单端线路基本信息',
        'relations': [_rel('station', 'ST_ID', '0112')],
    },
    'SG_DEV_ALACLINEEND_B': {
        'object_type': '1214', 'label': '单端线端', 'description': '单端线端基本信息',
        'relations': [_rel('line', 'LINE_ID', '1213'), _rel('station', 'ST_ID', '0112')],
    },
    'SG_DEV_BREAKER_B': {
        'object_type': '1321', 'label': '断路器', 'description': '断路器基本信息',
        'relations': [_rel('station', 'ST_ID', '0111', '0112'), _rel('bay', 'BAY_ID', '0121')],
    },
    'SG_DEV_SHUNTREACTOR_B': {
        'object_type': '1401', 'label': '并联电抗器', 'description': '并联电抗器基本信息',
        'relations': [_rel('station', 'ST_ID', '0112'), _rel('bay', 'BAY_ID', '0121')],
    },
    'SG_DEV_SHUNTCAPACITOR_B': {
        'object_type': '1402', 'label': '并联电容器', 'description': '并联电容器基本信息',
        'relations': [_rel('station', 'ST_ID', '0111', '0112'), _rel('busbar', 'BUSBAR_ID', '1301'), _rel('bay', 'BAY_ID', '0121')],
    },
    'SG_DEV_SVC_B': {
        'object_type': '1403', 'label': 'SVC', 'description': 'SVC基本信息',
        'relations': [_rel('station', 'ST_ID', '0111', '0112'), _rel('bay', 'BAY_ID', '0121')],
    },
    'SG_DEV_SVG_B': {
        'object_type': '1404', 'label': 'SVG', 'description': 'SVG基本信息',
        'relations': [_rel('station', 'ST_ID', '0111', '0112')],
    },
    'SG_DEV_ACFILTER_B': {
        'object_type': '1405', 'label': '交流滤波器', 'description': '交流滤波器基本信息',
        'relations': [_rel('station', 'ST_ID', '0111', '0112', '0113'), _rel('bay', 'BAY_ID', '0121')],
    },
    'SG_DEV_SYNCCONDENSER_B': {
        'object_type': '1406', 'label': '调相机', 'description': '调相机基本信息',
        'relations': [_rel('station', 'ST_ID', '0111', '0112'), _rel('bay', 'BAY_ID', '0121')],
    },
    'SG_DEV_DCFILTER_B': {
        'object_type': '1511', 'label': '直流滤波器', 'description': '直流滤波器基本信息',
        'relations': [_rel('station', 'ST_ID', '0113'), _rel('dc_pole', 'DCPOLE_ID', '0153'), _rel('pole_system', 'POLE_ID', '0151')],
    },
}

CODE_TO_CORE: dict[str, tuple[str, dict[str, Any]]] = {
    meta['object_type']: (table, meta) for table, meta in CORE_TABLES.items()
}

CODE_TO_SLUG: dict[str, str] = {
    '0101': 'pwrgrid',
    '0111': 'plant',
    '0112': 'substation',
    '0113': 'conversubstation',
    '0121': 'bay',
    '0150': 'hvdcsys',
    '0151': 'dcpolesys',
    '0153': 'dcpole',
    '0154': 'converter',
    '0160': 'storage_unit',
    '0165': 'storage_group',
    '0401': 'section',
    '0402': 'control_area',
    '0403': 'connection_line',
    '0408': 'load',
    '0416': 'spot_market',
    '0419': 'tnode',
    '0421': 'cpsm_node',
    '0423': 'orderly_power',
    '0457': 'dc_control_area',
    '1101': 'generator',
    '1104': 'inverter',
    '1108': 'convergence_line',
    '1201': 'acline',
    '1202': 'aclineseg',
    '1203': 'dev_tnode',
    '1204': 'tline',
    '1206': 'dcline',
    '1209': 'tower',
    '1210': 'aclineend',
    '1211': 'dclineend',
    '1212': 'tlineend',
    '1213': 'alacline',
    '1214': 'alaclineend',
    '1301': 'busbar',
    '1311': 'transformer',
    '1312': 'winding',
    '1315': 'contransformer',
    '1316': 'conwinding',
    '1321': 'breaker',
    '1401': 'shuntreactor',
    '1402': 'shuntcapacitor',
    '1403': 'svc',
    '1404': 'svg',
    '1405': 'acfilter',
    '1406': 'synccondenser',
    '1511': 'dcfilter',
}


# A model domain is a verified read path, independent of scheduled indexing.
MODEL_DOMAINS = {
    CODE_TO_CORE[code][0]: domain
    for domain, codes in {
        'container': ('0101', '0111', '0112', '0113', '0150', '0151', '0153', '0154', '0401', '0121', '0160', '0165', '0402', '0403', '0408', '0416', '0419', '0421', '0423', '0457'),
        'dc': ('1511',),
        'generation': ('1101', '1104', '1108'),
        'transmission': ('1201', '1202', '1206', '1210', '1211', '1203', '1204', '1209', '1212', '1213', '1214'),
        'transformation': ('1301', '1311', '1312', '1315', '1316', '1321', '1401', '1402', '1403', '1404', '1405', '1406'),
    }.items()
    for code in codes
}

# Only observed identifier formats can veto a method. An unknown key proves no type.
ID_LENGTHS = {
    '0021': (10,), '0101': (10,), '0416': (10,), '0401': (14, 18),
    **dict.fromkeys(('0111', '0112', '0113', '0121', '0150', '0151', '0153',
                     '0402', '0403', '0423'), (14,)),
    **dict.fromkeys(('0154', '0160', '0165', '0408', '0419', '0421', '0457',
                     '1101', '1104', '1108', '1201', '1202', '1203', '1204', '1206',
                     '1209', '1210', '1211', '1212', '1213', '1214', '1301', '1311',
                     '1312', '1315', '1316', '1321', '1401', '1402', '1403', '1404',
                     '1405', '1406', '1511'), (18,)),
}


def object_code(value):
    key = str(value)
    if key.isascii() and key.isdigit() and len(key) in ID_LENGTHS.get(key[:4], ()):
        return key[:4]
    return None


def resolve_reference(rel, row, codes):
    field = rel['source_field']
    value = codes.get(field)
    if not value and str(row.get(field, '')).isdigit():
        value = row[field]
    if not value:
        return None, None
    allowed = rel['target_object_types']
    code = object_code(value)
    if code in allowed:
        return str(value), code
    # Explicit opaque source keys can only identify a single declared type.
    if not str(value).isdigit() and len(allowed) == 1 and str(value).isascii():
        return str(value), allowed[0]
    return str(value), None


def _text(value: Any, limit: int = 240) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        s = str(value).strip()
    elif isinstance(value, str):
        s = value.strip()
    else:
        return None
    if not s:
        return None
    return s[:limit]


def _scalar_id(value: Any) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        s = value.strip()
        return s[:200] if s else None
    return None


def _clean_table_label(raw: Any) -> str | None:
    label = _text(raw)
    if not label:
        return None
    for suffix in _SUFFIXES:
        if label.endswith(suffix) and len(label) > len(suffix):
            return label[:-len(suffix)]
    return label


def _scalar_attributes(row: dict[str, Any], *, skip: set[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in row.items():
        if not isinstance(k, str) or k in skip or v is None:
            continue
        if isinstance(v, (bool, int, float)):
            out[k] = v
        elif isinstance(v, str):
            text = v.strip()
            if text:
                out[k] = text[:_MAX_ATTR_TEXT]
        if len(out) >= _MAX_ATTRS:
            break
    return out


def _lookup_catalog_table_meta(table_upper: str, bus: Any) -> dict[str, Any] | None:
    """Read local SQLite table metadata without triggering network calls."""
    if bus is None or not hasattr(bus, 'directory_catalog'):
        return None
    try:
        catalog = bus.directory_catalog()
        if not hasattr(catalog, 'path') or not catalog.path.exists():
            return None
        with catalog.db() as db:
            state = db.execute(
                "SELECT active FROM targets WHERE key='dictionary:tables'"
            ).fetchone()
            if state and state['active']:
                rec = db.execute(
                    "SELECT payload FROM records WHERE target='dictionary:tables' "
                    "AND generation=? AND upper(json_extract(payload,'$.attributes.TABLE_NAME_ENG'))=?",
                    (state['active'], table_upper),
                ).fetchone()
                if rec:
                    item = json.loads(rec['payload'])
                    attrs = item.get('attributes') or {}
                    codes = item.get('source_codes') or {}
                    code = _scalar_id(codes.get('OBJECT_CODE') or attrs.get('OBJECT_CODE'))
                    label = _clean_table_label(attrs.get('TABLE_NAME_CHN'))
                    if code:
                        return {
                            'object_type': code,
                            'label': label or code,
                            'source_table': table_upper,
                            'description': _text(attrs.get('TABLE_NAME_CHN')),
                            'relations': [],
                        }
    except Exception:
        return None
    return None


def _resolve_table_meta(table_name: Any, bus: Any = None) -> dict[str, Any] | None:
    tbl = _text(table_name)
    if not tbl:
        return None
    upper = tbl.split('.')[-1].upper()
    if upper in CORE_TABLES:
        core = CORE_TABLES[upper]
        return {
            'object_type': core['object_type'],
            'label': core['label'],
            'source_table': upper,
            'description': core['description'],
            'relations': [dict(r) for r in core['relations']],
        }
    from_cat = _lookup_catalog_table_meta(upper, bus)
    if from_cat:
        return from_cat
    if upper.endswith('_B'):
        return {
            'object_type': upper,
            'label': upper,
            'source_table': upper,
            'description': None,
            'relations': [],
        }
    return None


def _type_entry_from_meta(meta: dict[str, Any]) -> dict[str, Any]:
    entry: dict[str, Any] = {
        'object_type': meta['object_type'],
        'label': meta['label'],
        'source_table': meta['source_table'],
    }
    if meta.get('description'):
        entry['description'] = meta['description']
    if meta.get('relations'):
        entry['relations'] = [dict(r) for r in meta['relations']]
    return entry


def _project_rows_as_objects(
    table_name: str,
    rows: list[Any],
    codes: list[Any],
    *,
    source_instance: str,
    bus: Any,
    candidate: bool,
    blocked_links: set[tuple[int, str]] | None = None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    meta = _resolve_table_meta(table_name, bus)
    if not meta:
        return None, []
    otype = meta['object_type']
    label = meta['label']
    source_table = meta['source_table']
    declared_rels = meta.get('relations') or []
    objects: list[dict[str, Any]] = []
    for idx, row in enumerate(rows[:MAX_OBJECT_ROWS]):
        if not isinstance(row, dict):
            continue
        code_row = codes[idx] if idx < len(codes) and isinstance(codes[idx], dict) else {}
        rec_id = _scalar_id(
            code_row.get('ID') if 'ID' in code_row else (row.get('ID') if 'ID' in row else row.get('id'))
        )
        rec_name = None
        for key in ('NAME', 'NAME_CHN', 'name', 'LABEL', 'label'):
            rec_name = _text(row.get(key))
            if rec_name:
                break
        if not rec_id or not rec_name:
            continue
        rels: list[dict[str, Any]] = []
        for rel in declared_rels:
            field = rel['source_field']
            if blocked_links and (idx, field) in blocked_links:
                continue
            fk_val, target_code = resolve_reference(rel, row, code_row)
            if target_code:
                rels.append({
                    'relation': rel['relation'],
                    'field': field,
                    'target_object_types': [target_code],
                    'target_object_id': fk_val,
                    'table': source_table,
                })
        obj: dict[str, Any] = {
            'object_ref': {
                'source_instance': source_instance,
                'object_type': otype,
                'object_id': rec_id,
            },
            'name': rec_name,
            'object_type_label': label,
            'source_table': source_table,
            'candidate': candidate,
            'attributes': _scalar_attributes(row, skip={'ID', 'id', 'NAME', 'name', 'NAME_CHN'}),
        }
        if rels:
            obj['relations'] = rels
        objects.append(obj)
    return _type_entry_from_meta(meta), objects


def _resolve_read_job_table(data: dict[str, Any], bus: Any) -> tuple[str | None, bool]:
    explicit_table = _text(data.get('table'))
    if explicit_table:
        return explicit_table, bool(data.get('aggregate'))
    job_id = _text(data.get('job_id'))
    if not job_id or bus is None or not hasattr(bus, 'db') or not hasattr(bus, '_job'):
        return None, False
    try:
        with bus.db() as db:
            _, plan = bus._job(db, job_id)
        return _text(plan.get('table')), bool(plan.get('aggregate'))
    except Exception:
        return None, False


def _merge_type(bucket: dict[str, dict[str, Any]], entry: dict[str, Any]) -> None:
    otype = entry['object_type']
    existing = bucket.get(otype)
    if existing is None:
        bucket[otype] = dict(entry)
        return
    if not existing.get('source_table') and entry.get('source_table'):
        existing['source_table'] = entry['source_table']
    if not existing.get('description') and entry.get('description'):
        existing['description'] = entry['description']
    if entry.get('relations') and not existing.get('relations'):
        existing['relations'] = entry['relations']
    if entry.get('label') and existing.get('label') == otype:
        existing['label'] = entry['label']


def national_catalog_revision(bus: Any = None, *, snapshot_revision: str | None = None, strict=False) -> str:
    """Compute a deterministic catalog revision from local catalog generations without source calls."""
    if snapshot_revision:
        return str(snapshot_revision)
    import hashlib

    parts: dict[str, Any] = {
        'provider': 'epri-national-dispatch-bus',
        'fingerprint': _text(getattr(bus, 'fingerprint', None)) or 'national-bus',
        'targets': [],
    }
    if bus is not None and hasattr(bus, 'directory_catalog'):
        try:
            catalog = bus.directory_catalog()
            if hasattr(catalog, 'path') and catalog.path.exists():
                with catalog.db() as db:
                    rows = db.execute(
                        'SELECT key, active FROM targets WHERE active IS NOT NULL ORDER BY key'
                    ).fetchall()
                    parts['targets'] = [[r['key'], r['active']] for r in rows]
        except Exception:
            if strict:
                from .source import BridgeError
                raise BridgeError("catalog_revision_unavailable") from None
    if bus is not None and getattr(bus, 'config', None):
        md = bus.config.get('metric_defaults') or {}
        if md.get('version'):
            parts['metric_defaults_version'] = md['version']
    raw = json.dumps(parts, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return 'rev_' + hashlib.sha256(raw).hexdigest()[:16]


def national_catalog_scope(config, bus=None, *, snapshot_revision=None, checked_revision=None):
    """The same identity is published by metadata resources and completed tool calls."""
    import hashlib

    source = config.get('source_fingerprint')
    if not source:
        if snapshot_revision:
            source = 'snapshot:' + snapshot_revision
        else:
            source = getattr(bus, 'fingerprint', None)
            if not source:
                source = hashlib.sha256(config['url'].encode()).hexdigest() if config.get('url') else 'national-bus'
    revision = checked_revision or national_catalog_revision(bus, snapshot_revision=snapshot_revision, strict=True)
    return {'source_instance': source, 'catalog_revision': revision,
            'schema_fingerprint': national_schema_fingerprint(bus, catalog_revision=revision)}


def national_schema_fingerprint(bus: Any = None, *, catalog_revision: str | None = None) -> str:
    """Compute a SHA-256 schema fingerprint over core tables and active catalog revision."""
    import hashlib

    rev = catalog_revision or national_catalog_revision(bus)
    payload = {
        'schema': SCHEMA,
        'catalog_revision': rev,
        'core_tables': {
            tbl: {
                'object_type': meta['object_type'],
                'relations': meta.get('relations', []),
            }
            for tbl, meta in sorted(CORE_TABLES.items())
        },
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return 'sha256:' + hashlib.sha256(raw).hexdigest()


def build_national_semantic_notes(
    operation: str,
    arguments: dict[str, Any] | None,
    data: Any,
) -> dict[str, Any] | None:
    """Extract bounded provenance.semantic_notes (<= 2 KB) from a national bus response."""
    if not isinstance(data, dict):
        return None
    from data_gateway.semantic_notes import build_semantic_notes
    from .unit_conventions import resolve_metric_unit, unit_convention_note

    args = arguments if isinstance(arguments, dict) else {}
    sample_seconds = None
    sm = args.get('sample_minutes')
    if isinstance(sm, int) and not isinstance(sm, bool) and sm > 0:
        sample_seconds = sm * 60
    elif isinstance(data.get('temporal_semantics'), dict):
        tsm = data['temporal_semantics'].get('sample_minutes')
        if isinstance(tsm, int) and not isinstance(tsm, bool) and tsm > 0:
            sample_seconds = tsm * 60
    elif isinstance(data.get('query'), dict):
        qsm = data['query'].get('sample_minutes')
        if isinstance(qsm, int) and not isinstance(qsm, bool) and qsm > 0:
            sample_seconds = qsm * 60

    unit_conv = data.get('unit_convention') if isinstance(data.get('unit_convention'), dict) else None
    binding_notes: list[dict[str, Any]] = []

    def maybe_add_binding_note(row: dict[str, Any], *, mid_hint: Any = None) -> None:
        if not isinstance(row, dict) or not row.get('catalog_table_mismatch'):
            return
        mid = _scalar_id(row.get('MEAS_ID') or row.get('metric_id') or mid_hint)
        defined = _text(row.get('TABLE_NAME_ENG') or row.get('defined_table'))
        expected = _text(row.get('expected_object_table'))
        note_text = _text(row.get('binding_note') or row.get('conflict_note')) or (
            f'目录定义表 {defined or "异构表"} 与对象类型不一致，按 object_type_match 挂接 {expected or "目标对象"} 可正常查询'
        )
        binding_notes.append({
            'measurement_id': mid,
            'kind': 'catalog_table_mismatch',
            'defined_table': defined,
            'resolved_via': _text(row.get('match_basis')) or 'object_type_match',
            'note': note_text,
        })

    if data.get('catalog_table_mismatch'):
        defs = data.get('metric_definitions') if isinstance(data.get('metric_definitions'), list) else []
        first_def = defs[0] if defs and isinstance(defs[0], dict) else {}
        maybe_add_binding_note(
            {
                'catalog_table_mismatch': True,
                'MEAS_ID': args.get('metric_id') or data.get('metric_id') or first_def.get('MEAS_ID'),
                'TABLE_NAME_ENG': first_def.get('TABLE_NAME_ENG'),
                'match_basis': data.get('match_basis'),
            }
        )

    resolutions = data.get('business_resolutions')
    if not isinstance(resolutions, list) and isinstance(data.get('business_resolution'), dict):
        resolutions = [data['business_resolution']]
    if isinstance(resolutions, list):
        convs = []
        for br in resolutions:
            if not isinstance(br, dict):
                continue
            metric = br.get('metric')
            if isinstance(metric, dict):
                maybe_add_binding_note(metric)
                if isinstance(metric.get('unit_convention'), dict):
                    convs.append(metric['unit_convention'])
                elif metric.get('MEAS_ID'):
                    convs.append(unit_convention_note(resolve_metric_unit(metric, metric_id=metric.get('MEAS_ID'))))
        if not unit_conv and convs:
            defaults = {c.get('domain_default') for c in convs if c.get('domain_default')}
            if len(defaults) == 1:
                unit_conv = convs[0]

    if isinstance(data.get('batch_results'), list):
        for item in data['batch_results']:
            if isinstance(item, dict):
                maybe_add_binding_note(item, mid_hint=item.get('metric_id'))
                if not unit_conv and isinstance(item.get('unit_convention'), dict):
                    unit_conv = item['unit_convention']

    if operation == 'search_national_directory' and args.get('kind') == 'metrics':
        rows = data.get('rows') if isinstance(data.get('rows'), list) else []
        for row in rows[:20]:
            maybe_add_binding_note(row)
        if not unit_conv and rows and isinstance(rows[0], dict) and isinstance(rows[0].get('unit_convention'), dict):
            unit_conv = rows[0]['unit_convention']

    if not unit_conv and operation in (
        'prepare_national_measurement_query',
        'fetch_national_measurements',
        'get_national_measurement_query',
        'read_national_measurements',
        'discover_national_measurements',
        'sample_national_measurement_windows',
        'analyze_national_measurement_series',
    ):
        mid = args.get('metric_id') or data.get('metric_id') or (data.get('query') or {}).get('metric_id')
        if mid:
            unit_conv = unit_convention_note(resolve_metric_unit(data.get('metric_definitions'), metric_id=mid))
        elif operation == 'analyze_national_measurement_series' and isinstance(data.get('inputs'), list) and data['inputs']:
            units = {inp.get('unit') for inp in data['inputs'] if isinstance(inp, dict) and inp.get('unit')}
            if len(units) == 1:
                only = next(iter(units))
                unit_conv = {'declared': None, 'domain_default': only, 'basis': 'grid_industry_default'}

    is_timeseries_or_window = bool(
        sample_seconds
        or args.get('start_time')
        or data.get('start_time')
        or data.get('window_check')
        or operation in (
            'prepare_national_measurement_query',
            'fetch_national_measurements',
            'get_national_measurement_query',
            'read_national_measurements',
            'sample_national_measurement_windows',
            'analyze_national_measurement_series',
        )
    )
    if not is_timeseries_or_window and not unit_conv and not binding_notes:
        return None
    return build_semantic_notes(
        sample_seconds=sample_seconds,
        timezone='Asia/Shanghai' if is_timeseries_or_window else None,
        window_semantics='left_closed_right_open' if is_timeseries_or_window else None,
        unit_convention=unit_conv,
        binding_notes=binding_notes or None,
    )


def project_directory_facts(
    operation: str,
    arguments: dict[str, Any] | None,
    data: Any,
    *,
    bus: Any = None,
    source_instance: str | None = None,
    catalog_revision: str | None = None,
) -> dict[str, Any] | None:
    """Project national-dispatch-bus responses into gateway-directory-facts/1."""
    if not isinstance(data, dict):
        return None
    from .unit_conventions import resolve_metric_unit

    args = arguments if isinstance(arguments, dict) else {}
    instance = (
        _text(source_instance)
        or _text(getattr(bus, 'fingerprint', None))
        or _text(data.get('source_fingerprint'))
        or 'national-bus'
    )

    types_by_code: dict[str, dict[str, Any]] = {}
    objects_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    metrics_by_key: dict[tuple[str, str], dict[str, Any]] = {}

    def add_metric(
        meas_id: Any,
        obj_type: Any,
        name: Any,
        *,
        type_label: Any = None,
        unit: Any = None,
        description: Any = None,
        source_table: Any = None,
        defined_table: Any = None,
        meas_type: Any = None,
    ) -> None:
        mid = _scalar_id(meas_id)
        mtype = _scalar_id(obj_type)
        mname = _text(name)
        if not (mid and mtype and mname):
            return
        unit_info = resolve_metric_unit(
            metric_id=mid,
            meas_type=meas_type,
            name=mname,
            descr=description,
            declared_unit=unit,
        )
        owner_table = CODE_TO_CORE[mtype][0] if mtype in CODE_TO_CORE else None
        raw_tbl = _text(source_table or defined_table)
        if raw_tbl:
            raw_tbl = raw_tbl.split('.')[-1].upper()
        primary_table = owner_table if raw_tbl == 'SG_SYS_MEAS_B' else raw_tbl
        entry: dict[str, Any] = {
            'measurement_id': mid,
            'measurement_object_type': mtype,
            'name': mname,
            'unit': unit_info['unit'],
            'unit_basis': unit_info['basis'],
        }
        tlabel = _text(type_label)
        if not tlabel and mtype in CODE_TO_CORE:
            tlabel = CODE_TO_CORE[mtype][1]['label']
        if tlabel:
            entry['measurement_object_type_label'] = tlabel
        if _text(description):
            entry['description'] = _text(description)
        if primary_table:
            entry['source_table'] = primary_table
        if owner_table and owner_table != primary_table:
            entry['owner_table'] = owner_table
        entry['metadata_tables'] = ['SG_SYS_MEAS_B']
        if raw_tbl and owner_table and raw_tbl not in (owner_table, 'SG_SYS_MEAS_B'):
            compat = [v for v in dict.fromkeys((mtype, CODE_TO_SLUG.get(mtype))) if v]
            entry['catalog_table_mismatch'] = True
            entry['defined_table'] = raw_tbl
            entry['compatible_object_types'] = compat
            entry['binding_note'] = f'目录定义表 {raw_tbl} 与对象类型不一致，按 object_type_match 挂接 {owner_table} 可正常查询'
        metrics_by_key[(mtype, mid)] = entry

    if operation == 'discover_national_bus':
        group = data.get('object_group') or {}
        members = group.get('members', [])
        tables = {m['object']['table'] for m in members if m.get('object')}
        section = data.get('section_summary')
        if section:
            tables = {'SG_CON_SECTION_B'}
        for tbl, meta in CORE_TABLES.items():
            if tables and tbl not in tables:
                continue
            _merge_type(types_by_code, _type_entry_from_meta({**meta, 'source_table': tbl}))
        resolutions = data.get('business_resolutions')
        if section:
            resolutions = [dict(object_table='SG_CON_SECTION_B', object_candidates=[
                dict(ID=r['section_id'], NAME=r['name']) for r in section['candidates']])]
        if members:
            resolutions = [dict(object_table=m['object']['table'], object=m['object'])
                           for m in members if m.get('object')]
        if not isinstance(resolutions, list):
            resolutions = [data.get('business_resolution')]
        for br in resolutions:
            if not isinstance(br, dict):
                continue
            tbl = _text(br.get('object_table'))
            meta = _resolve_table_meta(tbl, bus) if tbl else None
            if meta and isinstance(br.get('object'), dict):
                obj_info = br['object']
                oid = _scalar_id(obj_info.get('id'))
                oname = _text(obj_info.get('name'))
                if oid and oname:
                    objects_by_key[(meta['object_type'], oid)] = {
                        'object_ref': {
                            'source_instance': instance,
                            'object_type': meta['object_type'],
                            'object_id': oid,
                        },
                        'name': oname,
                        'object_type_label': meta['label'],
                        'source_table': meta['source_table'],
                        'candidate': False,
                    }
            elif meta and isinstance(br.get('object_candidates'), list):
                cands = br['object_candidates']
                if cands:
                    _, objs = _project_rows_as_objects(
                        meta['source_table'], cands, [], source_instance=instance, bus=bus, candidate=True
                    )
                    for item in objs:
                        ref = item['object_ref']
                        objects_by_key[(ref['object_type'], ref['object_id'])] = item
            metric_row = br.get('metric')
            if isinstance(metric_row, dict) and meta:
                add_metric(
                    metric_row.get('MEAS_ID'),
                    meta['object_type'],
                    metric_row.get('NAME_CHN'),
                    type_label=meta['label'],
                    unit=metric_row.get('unit') or metric_row.get('UNIT'),
                    description=metric_row.get('DESCR'),
                    source_table=meta['source_table'],
                    defined_table=metric_row.get('TABLE_NAME_ENG'),
                    meas_type=metric_row.get('MEAS_TYPE'),
                )

    elif operation == 'discover_national_measurements':
        from .measurements import METHOD_OBJECT_CODE
        raw_models = data.get('object_models')
        if isinstance(raw_models, dict):
            for label, spec in raw_models.items():
                if not isinstance(spec, dict):
                    continue
                meta = _resolve_table_meta(spec.get('table'), bus)
                if meta:
                    entry = _type_entry_from_meta(meta)
                    if _text(label) and meta['object_type'] not in CODE_TO_CORE:
                        entry['label'] = _text(label)
                    _merge_type(types_by_code, entry)
        method_arg = _text(args.get('method'))
        obj_code = METHOD_OBJECT_CODE.get(method_arg) if method_arg else None
        if obj_code and isinstance(data.get('batch_results'), list):
            for item in data['batch_results']:
                if not isinstance(item, dict) or not item.get('metric_id'):
                    continue
                m_default = item.get('metric_default') if isinstance(item.get('metric_default'), dict) else {}
                add_metric(
                    item.get('metric_id'),
                    obj_code,
                    m_default.get('name') or item.get('business_metric') or item.get('metric_id'),
                    unit=item.get('unit'),
                    description=m_default.get('description'),
                )

    elif operation == 'search_national_directory':
        kind = args.get('kind')
        rows = data.get('rows') if isinstance(data.get('rows'), list) else []
        codes = data.get('codes') if isinstance(data.get('codes'), list) else []
        for idx, row in enumerate(rows[:200]):
            if not isinstance(row, dict):
                continue
            code_row = codes[idx] if idx < len(codes) and isinstance(codes[idx], dict) else {}
            if kind == 'types':
                otype = _scalar_id(code_row.get('CODE') or row.get('CODE'))
                name_chn = _text(row.get('NAME_CHN'))
                name_eng = _text(row.get('NAME_ENG'))
                if not (otype and name_chn):
                    continue
                cat = _text(row.get('CATEGORY'))
                cat_label = CATEGORY_LABELS.get(cat, '') if cat else ''
                desc_parts = [p for p in (cat_label or cat, name_eng) if p]
                entry: dict[str, Any] = {
                    'object_type': otype,
                    'label': name_chn,
                }
                if desc_parts:
                    entry['description'] = ' · '.join(desc_parts)
                if otype in CODE_TO_CORE:
                    core_tbl, core_meta = CODE_TO_CORE[otype]
                    entry['source_table'] = core_tbl
                    if core_meta.get('relations'):
                        entry['relations'] = [dict(r) for r in core_meta['relations']]
                _merge_type(types_by_code, entry)
            elif kind == 'tables':
                tbl_eng = _text(row.get('TABLE_NAME_ENG'))
                if not tbl_eng or not tbl_eng.upper().endswith('_B'):
                    continue
                obj_code = _scalar_id(code_row.get('OBJECT_CODE') or row.get('OBJECT_CODE'))
                if not obj_code:
                    continue
                meta = _resolve_table_meta(tbl_eng, bus)
                label = (
                    (meta['label'] if tbl_eng.upper() in CORE_TABLES and meta else None)
                    or _clean_table_label(row.get('TABLE_NAME_CHN'))
                    or obj_code
                )
                entry = {
                    'object_type': obj_code,
                    'label': label,
                    'source_table': tbl_eng.upper(),
                }
                if _text(row.get('TABLE_NAME_CHN')):
                    entry['description'] = _text(row.get('TABLE_NAME_CHN'))
                if tbl_eng.upper() in CORE_TABLES and CORE_TABLES[tbl_eng.upper()].get('relations'):
                    entry['relations'] = [dict(r) for r in CORE_TABLES[tbl_eng.upper()]['relations']]
                _merge_type(types_by_code, entry)
            elif kind == 'metrics':
                meas_id = code_row.get('MEAS_ID') or row.get('MEAS_ID')
                obj_id = code_row.get('OBJ_ID') or row.get('OBJ_ID')
                name_chn = row.get('NAME_CHN')
                # A metric can be registered on a different table from its measurement object.
                tbl_eng = _text(code_row.get('TABLE_NAME_ENG') or row.get('TABLE_NAME_ENG'))
                otype = _scalar_id(obj_id)
                core = CODE_TO_CORE.get(otype)
                tbl_meta = _resolve_table_meta(core[0] if core else tbl_eng, bus)
                type_label = None
                if tbl_meta and otype:
                    if tbl_meta['object_type'] == otype:
                        type_label = tbl_meta['label']
                        _merge_type(types_by_code, _type_entry_from_meta(tbl_meta))
                    elif tbl_meta['object_type'] == tbl_meta['source_table']:
                        type_label = _clean_table_label(row.get('TABLE_NAME_CHN')) or otype
                        _merge_type(types_by_code, {'object_type': otype, 'label': type_label,
                                                    'source_table': tbl_meta['source_table']})
                add_metric(
                    meas_id,
                    obj_id,
                    name_chn,
                    type_label=type_label,
                    unit=row.get('unit') or row.get('UNIT'),
                    description=row.get('DESCR'),
                    source_table=tbl_eng.upper() if tbl_eng else None,
                    defined_table=tbl_eng.upper() if tbl_eng else None,
                    meas_type=code_row.get('MEAS_TYPE') or row.get('MEAS_TYPE'),
                )

    elif operation == 'query_national_model_records':
        page_index = args.get('page_index', 1)
        rows = data.get('rows') if isinstance(data.get('rows'), list) else []
        codes = data.get('codes') if isinstance(data.get('codes'), list) else []
        table = _text(args.get('table') or data.get('table'))
        if page_index == 1 and table and rows:
            single_confirmed = len(rows) == 1 and data.get('next_page') is None
            t_entry, objs = _project_rows_as_objects(
                table, rows, codes, source_instance=instance, bus=bus, candidate=not single_confirmed,
                blocked_links={(g['row_index'], g['field']) for g in data.get('relation_gaps', [])},
            )
            if t_entry and objs:
                _merge_type(types_by_code, t_entry)
                for item in objs:
                    ref = item['object_ref']
                    objects_by_key[(ref['object_type'], ref['object_id'])] = item

    elif operation == 'read_national_result':
        if not args.get('cursor'):
            rows = data.get('rows') if isinstance(data.get('rows'), list) else []
            codes = data.get('source_codes') if isinstance(data.get('source_codes'), list) else []
            table, is_agg = _resolve_read_job_table(data, bus)
            if not is_agg and table and rows:
                upper = table.split('.')[-1].upper()
                if upper in CORE_TABLES or upper.endswith('_B'):
                    single_confirmed = len(rows) == 1 and not data.get('next_cursor')
                    t_entry, objs = _project_rows_as_objects(
                        upper, rows, codes, source_instance=instance, bus=bus, candidate=not single_confirmed
                    )
                    if t_entry and objs:
                        _merge_type(types_by_code, t_entry)
                        for item in objs:
                            ref = item['object_ref']
                            objects_by_key[(ref['object_type'], ref['object_id'])] = item

    if not (types_by_code or objects_by_key or metrics_by_key):
        return None

    out: dict[str, Any] = {
        'schema': SCHEMA,
        'provider_id': 'epri-national-dispatch-bus',
        'source_instance': instance,
    }
    snap_rev = (data.get('snapshot') or {}).get('revision') if isinstance(data.get('snapshot'), dict) else None
    if catalog_revision or bus is not None or snap_rev:
        out['catalog_revision'] = catalog_revision or national_catalog_revision(bus, snapshot_revision=snap_rev)
    if types_by_code:
        out['object_types'] = list(types_by_code.values())
    if objects_by_key:
        out['objects'] = list(objects_by_key.values())
    if metrics_by_key:
        out['metrics'] = list(metrics_by_key.values())
    return out


def baseline_directory_facts(*, bus: Any = None, source_instance: str | None = None,
                             snapshot_revision: str | None = None, include_metrics: bool = True) -> dict[str, Any]:
    """Return baseline object_types, declared relations, and cached metrics without contacting the bus."""
    from .measurements import METHOD_OBJECT_CODE
    from .unit_conventions import resolve_metric_unit

    instance = (
        _text(source_instance)
        or _text(getattr(bus, 'fingerprint', None))
        or 'national-bus'
    )
    metrics_by_key: dict[tuple[str, str], dict[str, Any]] = {}

    def record_baseline_metric(
        mid: str | None,
        mtype: str | None,
        name: str | None,
        *,
        description: str | None = None,
        defined_table: str | None = None,
        meas_type: Any = None,
    ) -> None:
        if not (mid and mtype and name):
            return
        owner_table = CODE_TO_CORE[mtype][0] if mtype in CODE_TO_CORE else None
        raw_tbl = _text(defined_table)
        if raw_tbl:
            raw_tbl = raw_tbl.split('.')[-1].upper()
        primary_table = owner_table or (None if raw_tbl == 'SG_SYS_MEAS_B' else raw_tbl)
        unit_info = resolve_metric_unit(metric_id=mid, meas_type=meas_type, name=name, descr=description)
        entry: dict[str, Any] = {
            'measurement_id': mid,
            'measurement_object_type': mtype,
            'name': name,
            'unit': unit_info['unit'],
            'unit_basis': unit_info['basis'],
        }
        if mtype in CODE_TO_CORE:
            entry['measurement_object_type_label'] = CODE_TO_CORE[mtype][1]['label']
        if description:
            entry['description'] = _text(description)
        if primary_table:
            entry['source_table'] = primary_table
        entry['metadata_tables'] = ['SG_SYS_MEAS_B']
        if raw_tbl and primary_table and raw_tbl not in (primary_table, 'SG_SYS_MEAS_B'):
            compat = [v for v in dict.fromkeys((mtype, CODE_TO_SLUG.get(mtype))) if v]
            entry['catalog_table_mismatch'] = True
            entry['defined_table'] = raw_tbl
            entry['compatible_object_types'] = compat
            entry['binding_note'] = f'目录定义表 {raw_tbl} 与对象类型不一致，按 object_type_match 挂接 {primary_table} 可正常查询'
        metrics_by_key.setdefault((mtype, mid), entry)

    if include_metrics and not snapshot_revision and bus is not None and hasattr(bus, 'config') and isinstance(bus.config, dict):
        defaults = (bus.config.get('metric_defaults') or {}).get('entries') or []
        for item in defaults:
            if not isinstance(item, dict):
                continue
            mtype = METHOD_OBJECT_CODE.get(item.get('method'))
            record_baseline_metric(
                _scalar_id(item.get('metric_id')),
                mtype,
                _text(item.get('name')),
                description=_text(item.get('description')),
            )

    def record_row(attrs, codes, name=None):
        record_baseline_metric(
            _scalar_id(codes.get('MEAS_ID') or attrs.get('MEAS_ID')),
            _scalar_id(codes.get('OBJ_ID') or attrs.get('OBJ_ID')),
            _text(attrs.get('NAME_CHN') or name),
            description=_text(attrs.get('DESCR')),
            defined_table=_text(codes.get('TABLE_NAME_ENG') or attrs.get('TABLE_NAME_ENG')),
            meas_type=codes.get('MEAS_TYPE') or attrs.get('MEAS_TYPE'),
        )

    if include_metrics and snapshot_revision:
        catalog = bus.directory_catalog()
        if catalog.revision != snapshot_revision:
            raise ValueError("Snapshot revision changed")
        page = catalog.directory("metrics", limit=200)
        for attrs, codes in zip(page['rows'], page['codes'], strict=True):
            record_row(attrs, codes)
    elif include_metrics and bus is not None and hasattr(bus, 'directory_catalog'):
        try:
            catalog = bus.directory_catalog()
            if hasattr(catalog, 'db'):
                with catalog.db() as db:
                    row = db.execute("SELECT active FROM targets WHERE key='dictionary:metrics'").fetchone()
                    if row and row['active']:
                        for (payload,) in db.execute(
                            "SELECT payload FROM atlas_metrics WHERE generation=? "
                            "ORDER BY (CASE WHEN json_extract(payload,'$.attributes.OBJ_ID')='0101' THEN 0 ELSE 1 END), identity LIMIT 200",
                            (row['active'],),
                        ):
                            item = json.loads(payload)
                            record_row(item.get('attributes') or {}, item.get('source_codes') or {}, item.get('name'))
        except Exception:
            pass

    out: dict[str, Any] = {
        'schema': SCHEMA,
        'provider_id': 'epri-national-dispatch-bus',
        'source_instance': instance,
        'object_types': [
            _type_entry_from_meta({**meta, 'source_table': tbl})
            for tbl, meta in CORE_TABLES.items()
        ],
    }
    if bus is not None:
        rev = national_catalog_revision(bus, snapshot_revision=snapshot_revision)
        out['catalog_revision'] = rev
        out['schema_fingerprint'] = national_schema_fingerprint(bus, catalog_revision=rev)
    if metrics_by_key:
        out['metrics'] = list(metrics_by_key.values())[:200]
    return out
