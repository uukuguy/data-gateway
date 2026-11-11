"""Resolve optional query bounds from source data, without inventing a recent window."""
from datetime import datetime
import re
from zoneinfo import ZoneInfo
from data_gateway.source_errors import SourceError
from grid_database.database.drivers import quote

ZONE = ZoneInfo('Asia/Shanghai')


def resolve_time_arguments(gateway, name, arguments):
    args = dict(arguments)
    if 'start_time' not in args and 'end_time' not in args:
        return args
    if not args.get('end_time'):
        args['end_time'] = datetime.now(ZONE).isoformat()
    if args.get('start_time'):
        return args
    backend = gateway.database
    if backend is None:
        raise SourceError('time_range_unavailable', '当前提供方无法确定最早数据时间，请指定开始日期。')
    selectors = []
    refs = [args.get('metric_ref')] + [q.get('metric_ref') for q in args.get('queries', []) if isinstance(q, dict)]
    mapping_ids = {r.get('mapping_id') for r in refs if isinstance(r, dict)}
    if args.get('mapping'):
        mapping_ids.add(args['mapping'])
    for mapping in gateway.catalog.settings.database_series:
        if mapping.id in mapping_ids:
            selectors.append((mapping.table_pattern, mapping.time_column, mapping.timezone))
    if name in {'query_grid_weather', 'summarize_grid_weather_days', 'align_grid_weather_with_metric'}:
        selectors.append(('SG_CON_PWRGRID_H_WEATHERLIVE_{year}', 'DATE_TIME', 'Asia/Shanghai'))
    if name == 'query_distribution_events':
        from .observations import EVENTS
        if args.get('event_type') in EVENTS:
            pattern, field, *_ = EVENTS[args['event_type']]
            selectors.append((pattern+'_{year}', field, 'Asia/Shanghai'))
    if name == 'summarize_distribution_outages':
        selectors.append(('SG_DEV_DPWRTRANSFM_H_OUTAGE_{year}', 'POWER_OFF_ST', 'Asia/Shanghai'))
    if not selectors:
        raise SourceError('time_range_unavailable', '当前工具无法从已登记来源确定最早时间，请指定开始日期。')
    earliest = None
    for pattern, field, zone in selectors:
        expression = re.compile(re.escape(pattern).replace(r'\{year\}', r'\d{4}'), re.IGNORECASE)
        for table in backend._catalog():
            if not table.available or not (expression.fullmatch(table.key) or expression.fullmatch(table.name)):
                continue
            columns = {c['name']: c['data_type'] for c in backend.describe_table(table.key)['columns']}
            if field not in columns:
                continue
            ordered = backend.driver.ordering(quote(field), columns[field])
            with backend.driver.session() as session:
                rows = session.read(f'SELECT MIN({ordered}) AS FIRST_TIME FROM {table.physical}', [], 1)
            value = rows[0].get('FIRST_TIME') if rows else None
            if value is None:
                continue
            stamp = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace('Z', '+00:00'))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=ZoneInfo(zone))
            earliest = stamp if earliest is None or stamp < earliest else earliest
    if earliest is None:
        raise SourceError('time_range_unavailable', '已登记来源没有可确定的最早记录时间；未执行数据查询。')
    args['start_time'] = earliest.astimezone(ZONE).isoformat()
    return args
