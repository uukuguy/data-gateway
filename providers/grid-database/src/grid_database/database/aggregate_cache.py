"""Whole-table count, min and max for snapshot tables, without scanning every row.

The import ledger already stores the row count. A column that leads an index can
answer its raw minimum and maximum from the index ends. Numeric collations and
mixed timestamp text are not guessed from that order.
"""
from contextlib import closing
from datetime import datetime, timezone, timedelta
import json
import math
import time
from pathlib import Path
import re
import sqlite3
import threading

from grid_database.database.drivers import quote


_LOCKS = {}
_LOCK_GUARD = threading.Lock()
_TIMESTAMP = re.compile(r'\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(\.\d+)?\Z')
_BASIS = 'snapshot_import_row_count_and_index_endpoints'
CACHE_VERSION = 3
LARGE_TABLE_ROWS = 100_000


def _lock(path):
    with _LOCK_GUARD:
        found = _LOCKS.get(path)
        if found is None:
            found = threading.Lock()
            _LOCKS[path] = found
        return found


def _numeric(data_type):
    text = str(data_type or '').upper()
    return any(token in text for token in ('INT', 'NUMBER', 'NUMERIC', 'DECIMAL', 'REAL', 'FLOAT', 'DOUBLE'))


def _temporal(data_type):
    return str(data_type or '').upper() in {'DATE', 'TIMESTAMP', 'DATETIME', 'TIME'}


def _timestamp_shape(value):
    if value is None:
        return None
    match = _TIMESTAMP.fullmatch(str(value))
    return None if match is None else (match.group(1) or '')


class TableAggregateCache:
    def __init__(self, path):
        self.path = None if path is None else Path(path)

    def read(self, key):
        if self.path is None or not self.path.is_file():
            return None
        with closing(sqlite3.connect(self.path, timeout=5)) as connection:
            row = connection.execute('SELECT payload FROM table_aggregate WHERE cache_key=?', (key,)).fetchone()
        return None if row is None else json.loads(row[0])

    def write(self, key, payload):
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=5)) as connection:
            connection.execute('CREATE TABLE IF NOT EXISTS table_aggregate (cache_key TEXT PRIMARY KEY, built_at TEXT NOT NULL, payload TEXT NOT NULL)')
            connection.execute('INSERT OR REPLACE INTO table_aggregate VALUES (?,?,?)',
                               (key, payload['built_at'], json.dumps(payload, ensure_ascii=False, default=str)))
            connection.commit()


def table_build_budget(table, previous=None):
    """Use optimizer estimates only for scheduling, never as exact business counts."""
    rows = table.row_count
    base = 300 if rows is None else 60 + math.ceil(max(0, rows - 100_000) / 1_000_000) * 10
    observed = (previous or {}).get('elapsed_seconds') or 0
    return min(1800, max(60, base, math.ceil(observed * 1.5)))


def attempt_cache(cache_path):
    path = Path(cache_path)
    return TableAggregateCache(path.with_name('table-aggregate-attempts.sqlite3'))


def _identity(backend, table):
    return json.dumps({'source': backend.source_id, 'snapshot': backend.snapshot_id or getattr(backend.driver, '_loaded_snapshot_id', None),
                       'files': backend.driver.cache_identity(), 'table': table.key}, sort_keys=True, default=str)


def _leading_indexes(backend, table):
    leaders = {}
    for index in backend.driver.indexes(table):
        columns = index.get('columns') or []
        if columns and columns[0] not in leaders:
            leaders[columns[0]] = index['name']
    return leaders


def _read_one(backend, sql):
    with backend.driver.session(timeout=2) as session:
        rows = session.read(sql, (), 1)
    return None if not rows else next(iter(rows[0].values()))


def _column_profile(backend, table, column, index_name, data_type):
    physical, indexed = table.physical, quote(index_name)
    named = quote(column)
    has_null = _read_one(backend, 'SELECT 1 FROM ' + physical + ' INDEXED BY ' + indexed + ' WHERE ' + named + ' IS NULL LIMIT 1') is not None
    info = {'nulls': has_null}
    if _numeric(data_type):
        return info
    low = _read_one(backend, 'SELECT ' + named + ' FROM ' + physical + ' INDEXED BY ' + indexed + ' WHERE ' + named + ' IS NOT NULL ORDER BY ' + named + ' LIMIT 1')
    high = _read_one(backend, 'SELECT ' + named + ' FROM ' + physical + ' INDEXED BY ' + indexed + ' WHERE ' + named + ' IS NOT NULL ORDER BY ' + named + ' DESC LIMIT 1')
    if _temporal(data_type):
        if low is None and high is None:
            info['min'] = info['max'] = None
            return info
        if _timestamp_shape(low) is None or _timestamp_shape(low) != _timestamp_shape(high):
            return info
    info['min'], info['max'] = low, high
    return info


def _read_row(backend, sql, parameters=()):
    with backend.driver.session(timeout=20) as session:
        rows = session.read(sql, parameters, 1)
    return None if not rows else rows[0]


def _month_style(value):
    text = str(value)
    match = re.fullmatch(r'\d{4}-\d{2}-\d{2}([ T])\d{2}:\d{2}:\d{2}(\.\d+)?', text)
    if match is None:
        return None
    return match.group(1), match.group(2) or ''


def _month_bounds(low, high):
    style = _month_style(low)
    if style is None or style != _month_style(high):
        return None
    separator, fraction = style
    start = (int(str(low)[:4]), int(str(low)[5:7]))
    stop = (int(str(high)[:4]), int(str(high)[5:7]))
    bounds = []
    year, month = start
    while (year, month) <= stop:
        if len(bounds) == 240:
            return None
        nxt_year, nxt_month = (year + 1, 1) if month == 12 else (year, month + 1)
        opening = f'{year:04d}-{month:02d}-01{separator}00:00:00{fraction}'
        closing = f'{nxt_year:04d}-{nxt_month:02d}-01{separator}00:00:00{fraction}'
        bounds.append((opening, closing))
        year, month = nxt_year, nxt_month
    return bounds


def _month_column(profile, leaders, types):
    for name, index_name in leaders.items():
        info = profile['columns'].get(name) or {}
        if _temporal(types.get(name)) and info.get('min') is not None and info.get('max') is not None:
            return name, index_name, info
    return None


def _build_months(backend, table, profile, leaders, types):
    chosen = _month_column(profile, leaders, types)
    if chosen is None:
        return {'column': None, 'buckets': []}
    name, index_name, info = chosen
    bounds = _month_bounds(info['min'], info['max'])
    if bounds is None:
        return {'column': None, 'buckets': []}
    physical, indexed, named = table.physical, quote(index_name), quote(name)
    statement = ('SELECT COUNT(*) AS n, MIN(' + named + ') AS mn, MAX(' + named + ') AS mx FROM ' + physical
                 + ' INDEXED BY ' + indexed + ' WHERE ' + named + ' >= ? AND ' + named + ' < ?')
    buckets = []
    for opening, month_end in bounds:
        row = _read_row(backend, statement, (opening, month_end))
        count = 0 if row is None else int(row['n'])
        buckets.append({'start': opening, 'end': month_end, 'n': count,
                        'min': None if count == 0 else row['mn'], 'max': None if count == 0 else row['mx']})
    return {'column': name, 'buckets': buckets}


def _dameng_marker(backend, table, column):
    named = quote(column)
    sql = ('SELECT ' + named + ' AS "marker" FROM ' + table.physical + ' WHERE '
           + named + ' IS NOT NULL ORDER BY ' + named + ' DESC FETCH FIRST 1 ROWS ONLY')
    with backend.driver.session() as session:
        rows = session.read(sql, (), 1)
    return None if not rows else str(rows[0]['marker'])


def _same_marker(left, right):
    if left == right:
        return True
    try:
        return datetime.fromisoformat(str(left)) == datetime.fromisoformat(str(right))
    except ValueError:
        return False


def _dameng_unchanged(backend, table, profile, force_check=False):
    if profile.get('source_changed'):
        return False
    markers = profile.get('change_markers') or {}
    if not markers:
        return None  # No timestamp evidence: do not guess that the source changed.
    checked = datetime.fromisoformat(profile.get('marker_checked_at') or profile['built_at'])
    if not force_check and (datetime.now(timezone.utc) - checked).total_seconds() < 60:
        return True
    columns = list(markers) if force_check else profile.get('fast_check_columns', list(markers))
    if not columns:
        return True
    observed = dict(profile.get('observed_change_markers') or markers)
    changed = False
    for column in columns:
        previous = markers[column]
        observed[column] = _dameng_marker(backend, table, column)
        changed = changed or not _same_marker(observed[column], previous)
    profile['observed_change_markers'] = observed
    profile['marker_checked_at'] = datetime.now(timezone.utc).isoformat()
    if changed:
        profile['source_changed'] = True
        profile['recheck_at'] = profile['expires_at'] = profile['marker_checked_at']
        return False
    profile['marker_checked_at'] = datetime.now(timezone.utc).isoformat()
    return True


def _dameng_count_profile(backend, table, leaders):
    columns = list(leaders)[:16]
    counts = ''.join(', COUNT(' + quote(name) + ') AS "c' + str(index) + '"' for index, name in enumerate(columns))
    with backend.driver.session() as session:
        row = session.read('SELECT COUNT(*) AS "n"' + counts + ' FROM ' + table.physical, (), 1)[0]
    now = datetime.now(timezone.utc)
    return {'cache_version': CACHE_VERSION, 'row_count': int(row['n']),
            'columns': {name: {'nulls': int(row['c' + str(index)]) != int(row['n'])} for index, name in enumerate(columns)},
            'months': {'column': None, 'buckets': []}, 'basis': 'dameng_exact_preprocessing',
            'built_at': now.isoformat(), 'expires_at': (now + timedelta(hours=24)).isoformat(),
            'recheck_at': (now + timedelta(hours=24)).isoformat(), 'change_markers': {}, 'fast_check_columns': []}


def _dameng_profile(backend, table, types):
    # NUM_ROWS is optimizer metadata, never an exact business count.
    leaders = _leading_indexes(backend, table)
    temporal = [name for name, kind in types.items() if _temporal(kind)]
    column = next((name for name in temporal if name.upper() == 'CREATE_TIME'), temporal[0] if temporal else None)
    if column is None:
        return _dameng_count_profile(backend, table, leaders)
    named = quote(column)
    counted = [name for name in leaders if name != column][:16]
    counts_sql = ''.join(', COUNT(' + quote(name) + ') AS "c' + str(index) + '"' for index, name in enumerate(counted))
    def stamp(value):
        if value is None:
            return None
        return datetime.fromisoformat(str(value)).isoformat(sep=' ', timespec='microseconds')
    def read(where='', parameters=()):
        sql = ('SELECT COUNT(*) AS "n", COUNT(' + named + ') AS "nonnull", MIN(' + named
               + ') AS "mn", MAX(' + named + ') AS "mx"' + (counts_sql if not where else '') + ' FROM ' + table.physical + where)
        with backend.driver.session() as session:
            return session.read(sql, parameters, 1)[0]
    marker_columns = [name for name in temporal if name.upper() in {'UPDATE_TIME', 'UPDATETIME', 'UPDATED_TIME', 'MODIFY_TIME', 'CREATE_TIME'}]
    markers = {name: _dameng_marker(backend, table, name) for name in marker_columns}
    row = read()
    low, high = stamp(row['mn']), stamp(row['mx'])
    bounds = [] if low is None and high is None else _month_bounds(low, high)
    if bounds is None:
        bounds = []
    buckets = []
    if bounds:
        sql = ('SELECT TO_CHAR(' + named + ', \'YYYY-MM\') AS "month", COUNT(*) AS "n", MIN('
               + named + ') AS "mn", MAX(' + named + ') AS "mx" FROM ' + table.physical
               + ' WHERE ' + named + ' IS NOT NULL GROUP BY TO_CHAR(' + named + ', \'YYYY-MM\')')
        with backend.driver.session() as session:
            grouped = {str(item['month']): item for item in session.read(sql, (), 240)}
        for opening, closing in bounds:
            item = grouped.get(opening[:7], {'n': 0, 'mn': None, 'mx': None})
            buckets.append({'start': opening, 'end': closing, 'n': int(item['n']),
                            'min': stamp(item['mn']), 'max': stamp(item['mx'])})
    # Avoid publishing buckets if concurrent writes changed the counted population.
    if bounds and sum(item['n'] for item in buckets) != int(row['nonnull']):
        raise ValueError('aggregate population changed during preprocessing')
    if any(_dameng_marker(backend, table, name) != value for name, value in markers.items()):
        raise ValueError('source marker changed during preprocessing')
    now = datetime.now(timezone.utc)
    return {'cache_version': CACHE_VERSION, 'row_count': int(row['n']),
            'columns': {column: {'nulls': int(row['nonnull']) != int(row['n']), 'min': low, 'max': high},
                        **{name: {'nulls': int(row['c' + str(index)]) != int(row['n'])} for index, name in enumerate(counted)}},
            'months': {'column': column if bounds else None, 'buckets': buckets},
            'basis': 'dameng_exact_preprocessing', 'built_at': now.isoformat(),
            'expires_at': (now + timedelta(hours=24)).isoformat(),
            'recheck_at': (now + timedelta(hours=24)).isoformat(),
            'fast_check_columns': [name for name in marker_columns if name in leaders],
            'change_markers': markers, 'marker_checked_at': now.isoformat()}


def _profile(backend, table, types):
    if backend.driver.name == 'dameng':
        return _dameng_profile(backend, table, types)
    if backend.driver.name != 'sqlite' or table.row_count is None:
        return None
    leaders = _leading_indexes(backend, table)
    columns = {}
    for name, index_name in leaders.items():
        columns[name] = _column_profile(backend, table, name, index_name, types.get(name, ''))
    profile = {'cache_version': CACHE_VERSION, 'row_count': int(table.row_count), 'columns': columns, 'basis': _BASIS,
               'built_at': datetime.now(timezone.utc).isoformat()}
    profile['months'] = _build_months(backend, table, profile, leaders, types)
    return profile


def _expires_at(profile):
    if profile.get('basis') == 'dameng_exact_preprocessing':
        built = datetime.fromisoformat(profile['built_at'])
        maximum = built + timedelta(hours=24)
        recheck = profile.get('recheck_at')
        return min(maximum, datetime.fromisoformat(recheck)).isoformat() if recheck else maximum.isoformat()
    return profile.get('expires_at')


def _fresh(profile):
    if not isinstance(profile, dict):
        return False
    now = datetime.now(timezone.utc)
    if profile.get('basis') == 'dameng_exact_preprocessing':
        try:
            built = datetime.fromisoformat(profile['built_at'])
            if built.tzinfo is None or built > now or now - built >= timedelta(hours=24):
                return False
        except (KeyError, ValueError, TypeError):
            return False
    return not profile.get('source_changed') and (not _expires_at(profile) or datetime.fromisoformat(_expires_at(profile)) > now) and profile.get('cache_version') == CACHE_VERSION and 'months' in profile and 'row_count' in profile


def source_update_info(profile):
    markers = profile.get('observed_change_markers') or profile.get('change_markers') or {}
    updates = {name: value for name, value in markers.items()
               if name.upper() in {'UPDATE_TIME', 'UPDATETIME', 'UPDATED_TIME', 'MODIFY_TIME'} and value is not None}
    field = max(updates, key=lambda name: str(updates[name])) if updates else None
    stale = bool(profile.get('source_changed')) or not _fresh(profile)
    reason = ('source_timestamp_changed' if profile.get('source_changed') else 'recheck_due' if stale else None)
    return {'data_last_updated_at': updates.get(field), 'data_update_field': field,
            'data_update_checked_at': profile.get('marker_checked_at'),
            'cache_stale': stale, 'cache_invalidation_reason': reason,
            'source_freshness_verified': False if profile.get('basis') == 'dameng_exact_preprocessing' else None}


def _cacheable(request, plan):
    aggregates = request.get('aggregates') or []
    if request.get('filters') or request.get('joins') or request.get('group_by') or not aggregates:
        return None
    if len(plan.get('tables') or []) != 1 or plan['tables'][0].get('alias') != 't':
        return None
    if any(not isinstance(item, dict) or item.get('op') not in {'count', 'min', 'max'} for item in aggregates):
        return None
    return aggregates


def _answer(profile, aggregates):
    row = {}
    for item in aggregates:
        alias, operation, field = item['as'], item['op'], item['field']
        if operation == 'count' and field == '*':
            row[alias] = profile['row_count']
            continue
        if not isinstance(field, str) or field.count('.') != 1 or not field.startswith('t.'):
            return None
        column = profile['columns'].get(field.split('.', 1)[1])
        if column is None:
            return None
        if operation == 'count':
            if column['nulls']:
                return None
            row[alias] = profile['row_count']
        elif operation not in column:
            return None
        else:
            row[alias] = column[operation]
    return row


def _load_profile(exploration, plan):
    cache = TableAggregateCache(getattr(exploration, 'aggregate_cache_path', None))
    if cache.path is None:
        return None, None, None
    table = exploration.backend._table(plan['tables'][0]['table_ref'])
    key = _identity(exploration.backend, table)
    if exploration.backend.driver.name == 'dameng':
        profile = cache.read(key)
        if not _fresh(profile):
            return cache, table, None
        if _fresh(profile):
            if _dameng_unchanged(exploration.backend, table, profile) is False:
                profile['recheck_at'] = profile['expires_at'] = datetime.now(timezone.utc).isoformat()
                cache.write(key, profile)
                return cache, table, None
            cache.write(key, profile)
        return cache, table, profile
    with _lock(key):
        profile = cache.read(key)
        if not _fresh(profile):
            if exploration.backend.driver.name == 'dameng':
                return cache, table, None
            described = exploration.backend.describe_table(table.key)
            types = {column['name']: column.get('data_type') for column in described.get('columns') or []}
            profile = _profile(exploration.backend, table, types)
            if profile is not None:
                cache.write(key, profile)
    return cache, table, profile


def _range_bounds(request, column):
    filters = request.get('filters') or []
    if request.get('joins') or request.get('group_by') or len(filters) != 1:
        return None
    item = filters[0]
    if not isinstance(item, dict) or item.get('op') != 'range' or item.get('field') != 't.' + column:
        return None
    value = item.get('value')
    if not isinstance(value, list) or len(value) != 2 or None in value:
        return None
    start, end = str(value[0]), str(value[1])
    if _timestamp_shape(start) is None or _timestamp_shape(start) != _timestamp_shape(end):
        return None
    if start >= end:
        return None
    return start, end


def _compose_months(backend, table, profile, aggregates, start, end):
    months = profile.get('months') or {}
    column = months.get('column')
    buckets = months.get('buckets') or []
    if not column or not buckets:
        return None
    if _timestamp_shape(start) != _timestamp_shape(buckets[0]['start']):
        return None
    leaders = None
    count = 0
    lowest = highest = None
    index_reads = 0
    for bucket in buckets:
        if bucket['n'] == 0 or bucket['max'] < start or bucket['min'] >= end:
            continue
        if bucket['min'] >= start and bucket['max'] < end:
            piece = {'n': bucket['n'], 'mn': bucket['min'], 'mx': bucket['max']}
        else:
            if backend.driver.name == 'dameng':
                return None
            if leaders is None:
                leaders = _leading_indexes(backend, table)
            index_name = leaders.get(column)
            if not index_name:
                return None
            named = quote(column)
            statement = ('SELECT COUNT(*) AS n, MIN(' + named + ') AS mn, MAX(' + named + ') AS mx FROM ' + table.physical
                         + ' INDEXED BY ' + quote(index_name) + ' WHERE ' + named + ' >= ? AND ' + named + ' < ?')
            opening = start if start > bucket['start'] else bucket['start']
            closing = end if end < bucket['end'] else bucket['end']
            row = _read_row(backend, statement, (opening, closing))
            piece = {'n': 0 if row is None else int(row['n']), 'mn': None if row is None else row['mn'], 'mx': None if row is None else row['mx']}
            index_reads += 1
        count += piece['n']
        if piece['mn'] is not None and (lowest is None or piece['mn'] < lowest):
            lowest = piece['mn']
        if piece['mx'] is not None and (highest is None or piece['mx'] > highest):
            highest = piece['mx']
    if not _range_answerable(profile, aggregates, column):
        return None
    row = {}
    for item in aggregates:
        if item['op'] == 'count':
            row[item['as']] = count
        elif item['op'] == 'min':
            row[item['as']] = lowest
        else:
            row[item['as']] = highest
    return row, {'served_from_cache': True, 'data_scan': False, 'basis': 'dameng_monthly_preprocessing' if profile['basis'] == 'dameng_exact_preprocessing' else 'monthly_index_buckets',
                 'built_at': profile['built_at'], 'expires_at': _expires_at(profile), 'row_count': count, 'index_range_reads': index_reads,
                 'source_freshness_verified': False if profile['basis'] == 'dameng_exact_preprocessing' else None,
                 'warning': ('达梦月桶为构建时统计，时间上界不变不能证明历史记录未修改；结果不是实时事务快照。' if profile['basis'] == 'dameng_exact_preprocessing' else '') + '时间段 count、min、max 按自然月预处理。整月直接取月桶；不足一个月的两端只扫该月的时间索引，不扫全表。'}


def _range_answerable(profile, aggregates, column):
    for item in aggregates:
        field = item.get('field')
        if item['op'] == 'count' and field == '*':
            continue
        if not isinstance(field, str) or field.count('.') != 1 or not field.startswith('t.'):
            return False
        name = field.split('.', 1)[1]
        if item['op'] == 'count':
            info = profile['columns'].get(name)
            if info is None or info.get('nulls'):
                return False
        elif item['op'] in {'min', 'max'} and name == column:
            continue
        else:
            return False
    return True


def whole_table_aggregate(exploration, request, plan):
    """Return the cached aggregate row and its description, or None when this request must scan."""
    aggregates = _cacheable(request, plan)
    if aggregates is None:
        return None
    _cache, _table, profile = _load_profile(exploration, plan)
    if profile is None:
        return None
    row = _answer(profile, aggregates)
    if row is None:
        return None
    return row, {'served_from_cache': True, 'data_scan': False, 'basis': profile['basis'],
                 'built_at': profile['built_at'], 'expires_at': _expires_at(profile), 'row_count': profile['row_count'],
                 'source_freshness_verified': False if profile['basis'] == 'dameng_exact_preprocessing' else None,
                 'warning': ('达梦统计为构建时结果，时间上界不变不能证明历史记录未修改；不代表实时事务快照。' if profile['basis'] == 'dameng_exact_preprocessing' else '全表 count、min、max 来自表聚合预处理缓存。count 用导入时核对过的行数；min、max 取索引起止，不扫描全表。')}


def refresh_expired(backend, cache_path, min_rows=LARGE_TABLE_ROWS, force=False, progress=None, table_ref=None):
    """Rebuild large-table aggregate caches whose snapshot identity or version is stale.

    A current entry is left in place. This is safe to run while the process starts;
    each table is rebuilt on its own, and a fresh cache is not scanned again.
    """
    import logging
    from data_gateway.execution_budget import request_budget
    log = logging.getLogger('data_gateway')
    if backend is None or backend.driver.name not in {'sqlite', 'dameng'} or cache_path is None:
        log.info('table aggregate cache startup skipped')
        return {'rebuilt': [], 'fresh': 0, 'skipped': 'unsupported'}
    cache = TableAggregateCache(cache_path)
    attempts = attempt_cache(cache_path)
    rebuilt, fresh, failed = [], 0, []
    tables = sorted(backend._catalog(), key=lambda t: (t.row_count is None, t.row_count or 0, t.key))
    for table in tables:
        if table_ref and table.key != table_ref:
            continue
        if not table.available or table.kind == 'view':
            continue
        if not table_ref and ((table.row_count is not None and table.row_count < min_rows) or (backend.driver.name == 'sqlite' and table.row_count is None)):
            continue
        key = _identity(backend, table)
        if progress:
            progress(table.key, 'checking', None)
        previous = attempts.read(key)
        budget_seconds = table_build_budget(table, previous)
        build_started = None
        with _lock(key), request_budget(budget_seconds):
            profile = cache.read(key)
            try:
                if not force and isinstance(profile, dict) and profile.get('cache_version') == CACHE_VERSION:
                    if backend.driver.name == 'dameng' and not profile.get('change_markers'):
                        # Migrate the previously cached time maximum without a new aggregate scan.
                        markers = {name: info['max'] for name, info in profile.get('columns', {}).items()
                                   if name.upper() in {'CREATE_TIME', 'UPDATE_TIME', 'UPDATETIME', 'UPDATED_TIME', 'MODIFY_TIME'}
                                   and info.get('max') is not None}
                        if markers:
                            profile['change_markers'] = markers
                            profile['fast_check_columns'] = []
                    current = _fresh(profile)
                    unchanged = (_dameng_unchanged(backend, table, profile, force_check=not current)
                                 if backend.driver.name == 'dameng' else current)
                    if current and unchanged is not False:
                        cache.write(key, profile)
                        fresh += 1
                        if progress:
                            progress(table.key, 'fresh', None)
                        continue
                    if unchanged is False and backend.driver.name == 'dameng':
                        cache.write(key, profile)
                    if unchanged is None and current:
                        if progress:
                            progress(table.key, 'unverifiable', '缺少可核对时间戳，未自动重建；可手动重建')
                        continue
                if not force and previous and previous.get('state') in {'building', 'failed'} and datetime.fromisoformat(previous['retry_after']) > datetime.now(timezone.utc):
                    if progress:
                        progress(table.key, 'cooldown', '上次失败或中断；下次自动尝试 ' + previous['retry_after'])
                    continue
                started = datetime.now(timezone.utc)
                build_started = time.monotonic()
                attempt = {'built_at': started.isoformat(), 'state': 'building', 'retry_after': (started + timedelta(hours=24)).isoformat(), 'budget_seconds': budget_seconds, 'estimated_rows': table.row_count}
                attempts.write(key, attempt)
                if progress:
                    progress(table.key, 'building', None)
                described = backend.describe_table(table.key)
                types = {column['name']: column.get('data_type') for column in described.get('columns') or []}
                profile = _profile(backend, table, types)
            except Exception as exc:
                failed.append(table.key)
                failed_at = datetime.now(timezone.utc)
                attempts.write(key, {'built_at': failed_at.isoformat(), 'state': 'failed', 'retry_after': (failed_at + timedelta(hours=24)).isoformat(), 'budget_seconds': budget_seconds, 'estimated_rows': table.row_count, 'elapsed_seconds': round(time.monotonic()-build_started,3) if build_started is not None else 0})
                if progress:
                    code = re.search(r'CODE:\s*(-?\d+)', str(exc))
                    detail = '源库查询超时（-608），可稍后重新构建' if code and code.group(1) == '-608' else type(exc).__name__ + (' (' + code.group(1) + ')' if code else '')
                    progress(table.key, 'failed', detail)
                log.exception('table aggregate cache rebuild failed table=%s', table.key)
                continue
            if profile is None:
                attempt['state'] = 'unsupported'
                attempt['elapsed_seconds'] = round(time.monotonic()-build_started,3)
                attempts.write(key, attempt)
                if progress:
                    progress(table.key, 'unsupported', None)
                continue
            cache.write(key, profile)
            attempt['state'] = 'succeeded'
            attempt['elapsed_seconds'] = round(time.monotonic()-build_started,3)
            attempts.write(key, attempt)
            rebuilt.append(table.key)
            if progress:
                progress(table.key, 'rebuilt', None)
            log.info('table aggregate cache rebuilt table=%s rows=%s months=%s', table.key, profile['row_count'], len((profile.get('months') or {}).get('buckets') or []))
    log.info('table aggregate cache startup rebuilt=%s fresh=%s', len(rebuilt), fresh)
    return {'rebuilt': rebuilt, 'fresh': fresh, 'failed': failed, 'skipped': None}


def cached_aggregate(exploration, request, plan):
    found = whole_table_aggregate(exploration, request, plan)
    if found is not None:
        return found
    aggregates = request.get('aggregates') or []
    if request.get('joins') or request.get('group_by') or not aggregates:
        return None
    if len(plan.get('tables') or []) != 1 or plan['tables'][0].get('alias') != 't':
        return None
    if any(not isinstance(item, dict) or item.get('op') not in {'count', 'min', 'max'} for item in aggregates):
        return None
    _cache, table, profile = _load_profile(exploration, plan)
    months = (profile or {}).get('months') or {}
    if table is None or not months.get('column'):
        return None
    bounds = _range_bounds(request, months['column'])
    if bounds is None:
        return None
    if not _range_answerable(profile, aggregates, months['column']):
        return None
    return _compose_months(exploration.backend, table, profile, aggregates, *bounds)
