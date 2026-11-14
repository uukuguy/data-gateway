"""One bounded source page locates observed numeric keys without guessed identities."""
import json
import math
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from .model_sources import integer
from .measurement import SourceError


def discover(service, route_id, limit=3):
    from .production_measurements import KEYS, cell_value
    integer(limit, 'limit', 1, 3)
    if route_id not in service.routes:
        raise ValueError('Unknown production route; discover routes first')
    route = service.routes[route_id]
    config = service.models._source(route['source_id'], online=True)
    tc = service.models._transport_config(config)
    tc = tc.model_copy(update={'max_response_bytes': min(tc.max_response_bytes, 65536)})
    budget = min(5, tc.timeout_seconds)
    projection = "ID,MEAS_TYPE,DATASOURCE_ID,TO_CHAR(CREATE_TIME,'YYYY-MM-DD HH24:MI:SS') AS CREATE_TIME," + ','.join(route['slots'])
    request = {'sql': 'SELECT ' + projection + ' FROM SG_DB:' + route['table'],
               'tablenameeng': route['table'], 'pageIndex': 1, 'pageSize': limit}
    raw = service.models.transport_factory(tc)._exchange(
        ('invoke ' + route['service'] + '.getDataListBySQL(' + json.dumps(request, separators=(',', ':')) + ')\r\n').encode(), timeout=budget)
    page = service._packet_keys(raw)
    records = page['values']
    if len(records) != min(page['count'], limit):
        raise SourceError('source_protocol_error', 'Sample count/page mismatch')
    keys, rejected = [], 0
    zone = ZoneInfo(route['timezone'])
    for row in records:
        if not isinstance(row, dict) or set(row) != set(KEYS + route['slots']):
            raise SourceError('source_protocol_error', 'Unexpected sample projection')
        values = {k: cell_value(v) for k, v in row.items()}
        if any(not isinstance(values[k], str) or not values[k] or len(values[k]) > 256 or any(ord(c) < 32 for c in values[k]) for k in KEYS[:3]):
            raise SourceError('source_protocol_error', 'Invalid sample identity')
        try:
            at = datetime.strptime(values['CREATE_TIME'], '%Y-%m-%d %H:%M:%S').replace(tzinfo=zone)
        except (ValueError, TypeError):
            raise SourceError('source_protocol_error', 'Invalid sample timestamp') from None
        if at.year != int(route['table'][-4:]) or at.minute or at.second:
            rejected += 1
            continue
        numeric = sum(type(values[s]) in (int, float) and math.isfinite(values[s]) for s in route['slots'])
        if not numeric:
            continue
        metric = service._metric(route, values['MEAS_TYPE'])
        arguments = {'route_id': route_id, 'object_id': values['ID'], 'metric_id': values['MEAS_TYPE'],
                     'data_source_id': values['DATASOURCE_ID'], 'start_time': at.isoformat(),
                     'end_time': (at + timedelta(hours=1)).isoformat()}
        keys.append({'object_id': values['ID'], 'metric_id': values['MEAS_TYPE'], 'data_source_id': values['DATASOURCE_ID'],
                     'sample_time': at.isoformat(), 'numeric_points_observed': numeric,
                     'unit': metric.get('unit'), 'unit_basis': metric.get('unit_basis'),
                     'prepare_arguments': arguments})
    data = {'route_id': route_id, 'model_source_id': route['source_id'], **service.environment(route),
            'source_fingerprint': service.fingerprint(route_id), 'keys': keys,
            'records_observed': len(records), 'rejected_sample_rows': rejected,
            'reported_rows': page['count'], 'search_complete': page['count'] <= limit,
            'whole_route_coverage_verified': False, 'load_state': 'unknown',
            'source_accessed': True, 'source_requests': 1, 'timeout_seconds': budget,
            'response_bytes_limit': tc.max_response_bytes, 'source_read_at': datetime.now(zone).isoformat(),
            'scope': 'Only first bounded source page; unordered, not representative or latest. Numeric points observed in returned hourly rows; no full-year or whole-table coverage claim.',
            'source_scan_cost': 'unknown; page/response/time budgets do not prove bounded source scanning',
            'empty_result_interpretation': 'No eligible numeric sample in this page; does not prove route empty or data not loaded.'}
    ref = service.store.put('production_keys', data)
    return {'result_ref': ref, **data}
