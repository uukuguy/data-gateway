"""Verify hourly and day-ahead raw records without a native measurement method."""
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
    from .unit_conventions import resolve_metric_unit, unit_convention_note
    code = history_object_code
    unit_info = resolve_metric_unit(metric_id=metric_id)
    result = dict(history_object_code=code, metric_id=metric_id, next_actions=[],
                  evidence_kind='hourly_source_records', numeric_coverage_verified=False,
                  slot_timing_verified=False, unit=unit_info['unit'],
                  unit_basis=unit_info['basis'], unit_convention=unit_convention_note(unit_info),
                  business_quality='unknown',
                  native_rpc_equivalence_verified=False)

    if code in DAY_AHEAD:
        result['evidence_kind'] = 'day_ahead_records'

    def stop(reason, message):
        return dict(result, state=reason, gaps=[dict(reason=reason, message=message)])

    special = code in SPECIAL and (code not in ('0402','0403','0457') or sample_minutes == 15)
    if code in DAY_AHEAD and sample_minutes != 15:
        return stop('day_ahead_interval_required', '仅核验日前数据，须按目录动作传 sample_minutes=15。')
    if (not lookup_source or any(v is not None for v in other.values()) or (code not in DAY_AHEAD and sample_minutes != (15 if special and code in ('0402','0403','0457') else 1))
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
    if code in DAY_AHEAD and (start.hour or end-start != timedelta(days=1) or len(oid) != 18):
        return stop('day_ahead_window_required', '需单个 18 位对象原码和完整的北京时间交易日，禁止扩展或截短原窗口。')
    catalog = bus.directory_catalog()
    declarations = catalog.directory('metrics', query=metric_id, object_code=code, limit=200)
    matches = [r for r in original_rows(declarations)
               if r.get('OBJ_ID') == code and r.get('MEAS_ID') == metric_id]
    if declarations.get('next_page') or len(matches) != 1:
        return stop('history_declaration_unconfirmed', '对象与指标的唯一声明未核实。')
    if special:
        return special_plan(bus, catalog, result, oid, start, end, stop)
    tables = catalog.directory('tables', object_code=code, limit=200)
    names = [r['TABLE_NAME_ENG'] for r in original_rows(tables) if r.get('OBJECT_CODE') == code]
    if code in DAY_AHEAD:
        if tables.get('next_page'):
            return stop('history_partition_unconfirmed', '日前目录不完整。')
        return discover_day_ahead(bus, catalog, names, result, oid, start, stop)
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


# Each contract is specific to the day-ahead partition, never to the intraday table.
# CORRIDROR_ID is the catalog's spelling in both the base and the fact table.
DAY_AHEAD = {
    '0421': ('CPSMNODE', 'CLEARDAM', 'ID', 'NODE_ID', ('PROLE', 'RELATION_AREA')),
    '0429': ('CPSMTLINE', 'TRANSTIELINEDAM', 'TLINE_ID', 'TLINE_ID', ('TLINE_DIRECTION',)),
    '0430': ('CPSMCORRIDOR', 'CORRIDORDAM', 'CORRIDROR_ID', 'CORRIDROR_ID', ('TLINE_ID',)),
}
DAY_SLOTS = [f'V{m//60:02}{m%60:02}' for m in range(15, 1441, 15)]


def day_ahead_check(code, base):
    if code not in DAY_AHEAD:
        return None
    family, _, base_key, key, dims = DAY_AHEAD[code]
    if base != f'SG_CON_{family}_B':
        return None
    return dict(scope='candidate_only_day_ahead_single_beijing_trade_day',
                object_key=base_key, record_key=key, dimensions=list(dims),
                constraint='仅核验日前原始记录。传北京时间零点到次日零点，保留交易维度，不推定单位、符号或结算口径。')


def discover_day_ahead(bus, catalog, names, result, oid, start, stop):
    code, mid = result['history_object_code'], result['metric_id']
    family, suffix, base_key, key, dims = DAY_AHEAD[code]
    base = f'SG_CON_{family}_B'
    suffixes = (suffix, 'NOCLEARDAM') if code == '0421' else (suffix,)
    tables = [f'SG_CON_{family}_F_{part}_{start.year}' for part in suffixes]
    if [n for n in names if n.endswith('_B')] != [base] or any(names.count(t) != 1 for t in tables):
        return stop('history_partition_unconfirmed', '未确认日前基础表和全部交易日分区。')
    result.update(object_table=base, checked_partitions=tables, object_id=oid,
                  trading_day=start.date().isoformat(), market_stage='day_ahead')
    model = query_sql(bus.call, base, [base_key],
                      f'SELECT {base_key} FROM SG_DB:{base} WHERE {base_key}={literal(oid)}',
                      page_size=2, query_class='model_detail')
    if model.get('next_page') or model['reported_count'] != 1 or list(original_rows(model)) != [{base_key: oid}]:
        return stop('history_object_unconfirmed', '未找到唯一的日前交易对象原码。')
    observed = []
    for part, table in zip(suffixes, tables, strict=True):
        candidate = _day_ahead_partition(bus, catalog, result, table, part, start, stop)
        if candidate['state'] == 'day_ahead_records_observed':
            observed.append(candidate)
        elif candidate['state'] != 'history_window_empty':
            return candidate
    if not observed:
        return stop('history_window_empty', '本交易日、对象和指标未观察到日前记录。')
    if len(observed) != 1:
        return stop('history_partition_ambiguous', '日前成交和未成交分区均有记录，禁止代选或合并。')
    selected, = observed
    bus.measurements().binding_atlas.observe_market(bus.fingerprint, selected['history_table'], oid, mid,
                                                    result['trading_day'], selected['bindings'])
    return selected


def _day_ahead_partition(bus, catalog, result, table, part, start, stop):
    code, mid, oid = result['history_object_code'], result['metric_id'], result['object_id']
    key, dims = DAY_AHEAD[code][3:]
    result = dict(result, history_table=table)
    if code == '0421':
        result['transaction_outcome'] = 'cleared' if part == 'CLEARDAM' else 'uncleared'
    definitions = catalog.directory('fields', table=table, limit=200)
    fields = {r['PROPERTY_NAME_ENG']: r['DATA_TYPE'] for r in original_rows(definitions)
              if r.get('TABLE_NAME_ENG') == table}
    expected = {key: 'VC(18)' if code == '0421' else 'VC(20)', 'PDATE': 'D',
                'DATA_TYPE': 'INT' if part == 'CLEARDAM' else 'VC(18)',
                'DATASOURCE_ID': 'VC(18)', 'UPDATE_TIME': 'T' if part == 'NOCLEARDAM' else 'D'}
    expected.update({d: 'VC(20)' if d == 'TLINE_ID' else 'INT' for d in dims})
    expected.update(dict.fromkeys(DAY_SLOTS, 'N(16,4)'))
    if definitions.get('next_page') or len(definitions['rows']) != len(expected) or fields != expected:
        return stop('history_schema_unconfirmed', '日前键、维度或槽位定义变化，需重新核实。')
    raw_mid = int(mid) if part == 'CLEARDAM' else mid
    fixed = {key: oid, 'DATA_TYPE': raw_mid, 'PDATE': start.strftime('%Y-%m-%d 00:00:00')}
    columns = [*fixed, 'DATASOURCE_ID', *dims, 'UPDATE_TIME', *DAY_SLOTS]
    where = ' AND '.join(f'{k}={literal(v)}' for k, v in fixed.items())
    sql = (f"SELECT {','.join(columns)} FROM SG_DB:{table} WHERE {where} "
           f"ORDER BY DATASOURCE_ID,{','.join(dims)}")
    page = query_sql(bus.call, table, columns, sql, page_size=32, timeout_seconds=20,
                     query_class='history_detail')
    if page.get('next_page') or page['reported_count'] != len(page['rows']):
        return stop('history_key_scan_incomplete', '日前候选超过单页预算或返回计数不一致，禁止按部分记录选择。')
    if not page['rows']:
        return stop('history_window_empty', '本交易日、对象和指标未观察到日前记录。')
    bindings, actions, seen = [], [], set()
    for row in original_rows(page):
        if (row.get(key) != oid or row.get('PDATE') != result['trading_day']
                or type(row.get('DATA_TYPE')) != type(raw_mid) or row['DATA_TYPE'] != raw_mid):
            return stop('history_identity_mismatch', '日前记录与交易日、对象或指标原码不一致。')
        try:
            source = source_id(row.get('DATASOURCE_ID'))
        except ValueError:
            return stop('history_dimension_unconfirmed', '日前数据源原码缺失或无效。')
        dimensions = {d: row.get(d) for d in dims}
        for d, v in dimensions.items():
            if d == 'TLINE_ID':
                if not isinstance(v, str) or not re.fullmatch('0429[0-9]{14}', v):
                    return stop('history_dimension_unconfirmed', '通道记录的联络线维度未核实。')
            elif type(v) is not int:
                return stop('history_dimension_unconfirmed', '日前交易方向、主体类型或调管范围未核实。')
        option = '|'.join([source, *map(str, dimensions.values())])
        if option in seen:
            return stop('history_duplicate_dimension', '同交易日、来源和交易维度出现多条记录，不按更新时间代选。')
        seen.add(option)
        if not all(s in row for s in DAY_SLOTS):
            return stop('history_slots_incomplete', '未返回完整的日前槽位字段。')
        count = sum(finite_slot(row[s]) for s in DAY_SLOTS)
        bindings.append(dict(option_id=option, data_source_id=source, dimensions=dimensions,
                             numeric_slots=count, expected_slots=96, nonnumeric_slots=96-count))
        scope = {**fixed, 'DATASOURCE_ID': source, **dimensions}
        filters = [dict(field=k, op='eq', value=v) for k, v in scope.items()]
        actions.append(dict(tool='prepare_national_query',
                            arguments=dict(table=table, columns=columns, filters=filters,
                                           page_size=2, max_source_calls=1, wait_seconds=15, inline_limit=2),
                            purpose=f'读取日前候选 {option} 的原始槽值，复核仅一行及原始维度，禁止跨候选拼接。'))
    choices = []
    if len(bindings) > 1:
        choices.append(dict(kind='data_source', object_id=oid, metric_id=mid, candidates=bindings,
                            total_candidates=len(bindings), recommended_option_id=None,
                            user_confirmation_recommended=True, ranking_basis='user_confirmation_recommended',
                            evidence_kind='day_ahead_records'))
    return dict(result, state='day_ahead_records_observed', bindings=bindings, choice_points=choices,
                next_actions=actions, slot_counts_verified=True,
                constraint='仅为日前交易记录。不同方向、主体、调管范围或联络线不可合并。V0015 至 V2400 不证明结算、区间边界或单位。')


# Additional catalog-confirmed routes; never fall back to a parent object's metric.
SPECIAL = {
    '1213': ('SG_DEV_ALACLINE_B', 'SG_DEV_ALACLINE_H1_MEA', 'ID', 'CREATE_TIME'),
    '1210': ('SG_DEV_ACLINEEND_B', 'SG_DEV_ACLINE_H1_MEA', 'ACLINEEND_ID', 'CREATE_TIME'),
    '1211': ('SG_DEV_DCLINEEND_B', 'SG_DEV_DCLINE_H1_MEA', 'DCLINEEND_ID', 'CREATE_TIME'),
    '0403': ('SG_CON_CONNECTIONLINE_B', 'SG_CON_CONNECTIONLINE_F_SCHEDULE', 'ID', 'CREATE_DATE'),
    '0402': ('SG_CON_CONTROLAREA_B', 'SG_CON_CONTROLAREA_F_SYSLOAD_FORECAST', 'ID', 'DATA_DATE'),
    '0457': ('SG_CON_DCCONTROLAREA_B', 'SG_CON_DCCONTROLAREA_F_SYSLOAD_FORECAST', 'ID', 'DATA_DATE'),
    '0021': (None, 'SG_ORG_DCC_H_RUNINDEX', 'ID', 'DATA_DATE'),
}


def special_plan(bus, catalog, result, oid, start, end, stop):
    code = result['history_object_code']
    base, family, key, stamp = SPECIAL[code]
    endpoint = key != 'ID'
    daily = code == '0021'
    single_line = code == '1213'
    hourly = stamp == 'CREATE_TIME'
    if not hourly and (start.hour or end-start != timedelta(days=1)):
        return stop('full_date_required', '按原始业务日期查询完整北京时间日，禁止自行扩窗。')
    table = f'{family}_{start.year}'
    columns = [key, stamp, 'MEAS_TYPE']
    if daily:
        columns += ['DATA_VERSION', 'MAX_VALUE', 'MIN_VALUE', 'INTEGRAL_POWER']
    else:
        columns += ['DATASOURCE_ID']
        if single_line:
            columns += ['ALACLINEEND_ID', *SLOTS]
        elif endpoint:
            columns += ['ID', 'ST_ID', *SLOTS]
        else:
            if stamp == 'DATA_DATE':
                columns.append('CREATE_DATE')
            if code == '0402':
                columns.append('V0000')
            columns.extend(DAY_SLOTS)
    fields = catalog.directory('fields', table=table, limit=200)
    declared = {r['PROPERTY_NAME_ENG'] for r in original_rows(fields) if r['TABLE_NAME_ENG'] == table}
    if fields.get('next_page') or not declared.issuperset(columns):
        return stop('history_schema_unconfirmed', '分区或所需字段不完整。')
    filters = [dict(field=key, op='eq', value=oid),
               dict(field='MEAS_TYPE', op='eq', value=str(int(result['metric_id'])) if daily else result['metric_id']),
               dict(field=stamp, op='gte' if hourly else 'eq', value=start.strftime('%Y-%m-%d %H:%M:%S'))]
    def unique(table_name, identity, names):
        sql = f"SELECT {','.join(names)} FROM SG_DB:{ident(table_name)} WHERE ID={literal(identity)}"
        page = query_sql(bus.call, table_name, names, sql, page_size=2, query_class='model_detail')
        rows = list(original_rows(page))
        if len(rows) == 1 and not page.get('next_page') and rows[0]['ID'] == identity:
            return rows[0]
    if base:
        model = unique(base, oid, ['ID','LINE_ID','ST_ID'] if endpoint else ['ID'])
        if not model:
            return stop('history_object_unconfirmed', '基础对象未唯一命中。')
    if hourly:
        filters.append(dict(field=stamp, op='lt', value=end.strftime('%Y-%m-%d %H:%M:%S')))
    if single_line:
        endpoint_table = 'SG_DEV_ALACLINEEND_B'
        sql = f'SELECT ID,LINE_ID FROM SG_DB:{endpoint_table} WHERE LINE_ID={literal(oid)}'
        page = query_sql(bus.call, endpoint_table, ['ID','LINE_ID'], sql, page_size=2, query_class='model_detail')
        ends = list(original_rows(page))
        if (page.get('next_page') or page['reported_count'] != 1 or len(ends) != 1
                or ends[0].get('LINE_ID') != oid or not re.fullmatch('1214[0-9]{14}', str(ends[0].get('ID')))):
            return stop('history_endpoint_unconfirmed', '单端线路未唯一关联到同一线路的线端，禁止代用其他端点。')
        result.update(line_endpoint_id=ends[0]['ID'])
        filters.append(dict(field='ALACLINEEND_ID', op='eq', value=ends[0]['ID']))
    if endpoint:
        parent = model.get('LINE_ID')
        if not parent or not unique(base.replace('END_B','_B'), parent, ['ID']):
            return stop('history_parent_unconfirmed', '线端所属线路未唯一核实。')
        result.update(parent_line_id=parent, station_id=model.get('ST_ID'))
    result.update(state='record_plan_ready', history_table=table, object_id=oid,
                  evidence_kind='single_ended_line' if single_line else 'daily_statistics' if daily else 'line_endpoint' if endpoint else 'schedule_or_forecast',
                  model_verified=bool(base), requested_window_verified=False,
                  constraint='仅生成读取计划。线端须逐行核对所属线路和厂站。来源、创建日期、数据日期及版本分别保留，不混算。日统计不能证明组织层级，计划预测不能代替实绩。')
    if single_line:
        result['constraint'] = '仅生成原窗口的单端线路记录计划。按线路 ID 和所属线端 ALACLINEEND_ID 同时限定，逐来源保留原始槽值，未证明单位和业务质量。'
    result['next_actions'].append(dict(tool='prepare_national_query',
        arguments=dict(table=table, columns=columns, filters=filters, page_size=100,
                       max_source_calls=4, wait_seconds=15, inline_limit=10),
        purpose=result['constraint']))
    return result
