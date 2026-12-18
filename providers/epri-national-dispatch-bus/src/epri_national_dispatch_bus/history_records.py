"""Bounded verification for hourly source records without a native measurement method."""
import re
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from .measurements import METHOD_OBJECT_CODE, source_id
from .operations import ident, literal
from .planning import aware
from .source import query_sql

KEYS = ['ID', 'CREATE_TIME', 'DATASOURCE_ID', 'MEAS_TYPE']
SLOTS = [f'V{i:02d}' for i in range(60)]
CHINA = ZoneInfo('Asia/Shanghai')


def original_rows(page):
    for row, codes in zip(page['rows'], page['codes'], strict=True):
        yield {k: codes[k] if codes.get(k) not in (None, '') else v for k, v in row.items()}


def finite_slot(value):
    try:
        return Decimal(str(value)).is_finite()
    except InvalidOperation:
        return False


def metric_key(value, field_type):
    text = str(value)
    if field_type == 'INT' and re.fullmatch('[0-9]{1,8}', text):
        return text.zfill(8)
    if field_type == 'VC(8)' and re.fullmatch('[0-9]{8}', text):
        return text
    return None


def discover_history(bus, history_object_code, object_ids=None, metric_id=None, start_time=None,
                     end_time=None, lookup_source=False, sample_minutes=1, **other):
    code = history_object_code
    result = dict(history_object_code=code, metric_id=metric_id, next_actions=[],
                  evidence_kind='hourly_source_records', numeric_coverage_verified=False,
                  slot_timing_verified=False, unit='unknown', business_quality='unknown',
                  native_rpc_equivalence_verified=False)

    def stop(reason, message):
        return dict(result, state=reason, gaps=[dict(reason=reason, message=message)])

    if (not lookup_source or any(v is not None for v in other.values()) or sample_minutes != 1
            or not re.fullmatch('[0-9]{4}', code or '') or code in METHOD_OBJECT_CODE.values()
            or not re.fullmatch('[0-9]{8}', metric_id or '') or not isinstance(object_ids, list)
            or len(object_ids) != 1 or not re.fullmatch('[0-9]{5,32}', object_ids[0])
            or not object_ids[0].startswith(code) or not start_time or not end_time):
        return stop('history_identity_required', '仅用于无原生方法的单个对象。需对象类型、原始对象 ID、八位指标、原窗口及 lookup_source=true，不混用方法或批量参数。')
    oid = object_ids[0]
    start, end = [aware(t).astimezone(CHINA) for t in (start_time, end_time)]
    if (not timedelta(0) < end-start <= timedelta(days=1)
            or any(t.minute or t.second or t.microsecond for t in (start, end))
            or (end-timedelta(seconds=1)).year != start.year):
        return stop('history_window_required', '仅支持同年分区内不超过一天的北京时间整点窗口，禁止改动原窗口。')
    catalog = bus.directory_catalog()
    declarations = catalog.directory('metrics', query=metric_id, object_code=code, limit=200)
    matches = [r for r in original_rows(declarations)
               if r.get('OBJ_ID') == code and r.get('MEAS_ID') == metric_id]
    if declarations.get('next_page') or len(matches) != 1:
        return stop('history_declaration_unconfirmed', '对象与指标的唯一声明未核实。')
    tables = catalog.directory('tables', object_code=code, limit=200)
    names = [r['TABLE_NAME_ENG'] for r in original_rows(tables) if r.get('OBJECT_CODE') == code]
    bases = [t for t in names if t.endswith('_B')]
    parts = [t for t in names if t.endswith(f'_H1_MEA_{start.year}')]
    if (tables.get('next_page') or len(bases) != 1 or len(parts) != 1
            or not bases[0].startswith(('SG_CON_', 'SG_DEV_'))
            or parts[0] != bases[0][:-2] + f'_H1_MEA_{start.year}'):
        return stop('history_partition_unconfirmed', '未确认唯一且适用的对象基础表和小时分区。')
    base, table = ident(bases[0]), ident(parts[0])
    result.update(object_table=base, history_table=table, object_id=oid)
    definitions = catalog.directory('fields', table=table, limit=200)
    fields = {r['PROPERTY_NAME_ENG']: r['DATA_TYPE'] for r in original_rows(definitions)
              if r.get('TABLE_NAME_ENG') == table}
    extras = sorted(fields.keys() - set(KEYS + SLOTS))
    typ = fields.get('MEAS_TYPE')
    if (definitions.get('next_page') or not set(KEYS + SLOTS) <= fields.keys()
            or extras not in ([], ['PG_ID']) or typ not in ('INT', 'VC(8)')
            or fields['CREATE_TIME'] not in ('T', 'D')
            or any(not str(t).startswith('N(') for k, t in fields.items() if k in SLOTS)):
        return stop('history_schema_unconfirmed', '分区字段或附加维度未核实，不能把线路、线端或不同采样槽位混用。')
    model = query_sql(bus.call, base, ['ID'], f'SELECT ID FROM SG_DB:{base} WHERE ID={literal(oid)}',
                      page_size=2, query_class='model_detail')
    if list(original_rows(model)) != [{'ID': oid}] or model.get('next_page'):
        return stop('history_object_unconfirmed', '基础表未返回唯一匹配的对象原码。')
    raw_metric = int(metric_id) if typ == 'INT' else metric_id
    lower, upper = [t.strftime('%Y-%m-%d %H:%M:%S') for t in (start, end)]
    filters = [dict(field=k, op=op, value=v) for k, op, v in (
        ('ID', 'eq', oid), ('MEAS_TYPE', 'eq', raw_metric),
        ('CREATE_TIME', 'gte', lower), ('CREATE_TIME', 'lt', upper))]
    columns = KEYS + extras + SLOTS
    sql = (f"SELECT {','.join(columns)} FROM SG_DB:{table} WHERE ID={literal(oid)} "
           f"AND MEAS_TYPE={literal(raw_metric)} AND CREATE_TIME>={literal(lower)} "
           f"AND CREATE_TIME<{literal(upper)} ORDER BY {','.join(columns)}")
    keys = query_sql(bus.call, table, columns, sql, page_size=200, query_class='history_detail',
                     timeout_seconds=60)
    if keys.get('next_page') or keys['reported_count'] != len(keys['rows']):
        return stop('history_key_scan_incomplete', '原窗口的来源键超出单页或计数不一致，不能按部分结果选择。')
    groups = defaultdict(set)
    counts = defaultdict(int)
    for row in original_rows(keys):
        ts = str(row.get('CREATE_TIME'))
        if (row.get('ID') != oid or metric_key(row.get('MEAS_TYPE'), typ) != metric_id
                or not re.fullmatch('[0-9]{13}', ts) or int(ts) % 3600000
                or not int(start.timestamp()*1000) <= int(ts) < int(end.timestamp()*1000)):
            return stop('history_identity_mismatch', '返回记录与对象、指标或原始小时不一致。')
        source = row.get('DATASOURCE_ID')
        grid = row.get('PG_ID') or None
        if not source or (grid is not None and not re.fullmatch('0101[0-9]{6}', str(grid))):
            return stop('history_dimension_unconfirmed', '记录来源或所属电网维度不完整。')
        key = source_id(source), grid
        group = groups[key]
        if any(slot not in row for slot in SLOTS):
            return stop('history_slots_incomplete', '源端未返回完整槽位字段，无法核验覆盖。')
        counts[key] += sum(finite_slot(row[slot]) for slot in SLOTS)
        if ts in group:
            return stop('history_duplicate_hour', '同来源、同维度存在重复小时，不能自动合并。')
        group.add(ts)
    if not groups:
        return stop('history_window_empty', '仅本次对象、指标和窗口未观察到记录。')
    if extras and any(grid is None for _, grid in groups):
        if any(grid is not None for _, grid in groups):
            return stop('history_dimension_unconfirmed', '电网维度混有空值，无法安全分组。')
        result['grid_dimension'] = 'unpopulated_in_requested_window'
    expected = (end-start)//timedelta(hours=1)
    result.update(state='history_keys_observed', metric_field_type=typ, bindings=[],
                  slot_counts_verified=True, choice_points=[],
                  constraint='按来源和电网维度分别读取原始槽值。有限数值槽数不证明分钟时标、单位、业务质量或 RPC 等价性。多选须确认，禁止自动合并。')
    for (source, grid), times in sorted(groups.items()):
        selected = filters + [dict(field='DATASOURCE_ID', op='eq', value=source)]
        if grid:
            selected.append(dict(field='PG_ID', op='eq', value=grid))
        result['bindings'].append(dict(data_source_id=source, grid_id=grid,
                                       observed_hours=len(times), expected_hours=expected,
                                       option_id=f'{source}|{grid or ""}', numeric_slots=counts[source, grid],
                                       expected_slots=60*expected, missing_hours=expected-len(times),
                                       nonnumeric_slots=60*len(times)-counts[source, grid]))
        result['next_actions'].append(dict(tool='prepare_national_query',
            arguments=dict(table=table, columns=columns, filters=selected,
                           page_size=24, max_source_calls=4, wait_seconds=15, inline_limit=24),
            purpose='按已核实的对象、指标、来源及维度读取原窗口的小时原始记录，禁止跨来源拼接。'))
    bindings = result['bindings']
    bus.measurements().binding_atlas.observe_hourly(
        bus.fingerprint, table, oid, metric_id, start.isoformat(), end.isoformat(), bindings)
    if len(bindings) > 1:
        result['choice_points'].append(dict(
            kind='data_source', object_id=oid, metric_id=metric_id,
            candidates=bindings, total_candidates=len(bindings), recommended_option_id=None,
            ranking_basis='user_confirmation_recommended', user_confirmation_recommended=True,
            evidence_kind='hourly_source_records'))
    return result
