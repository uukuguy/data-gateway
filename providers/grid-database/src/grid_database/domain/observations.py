"""Bounded weather observations and distribution events; no state reconstruction."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from grid_database.domain.business import BusinessObjects
from data_gateway.contracts import validate_window
from data_gateway.source_errors import SourceError

WEATHER = [('temperature', 'TEMPERATURE', '度'), ('humidity', 'HUMIDITY', '%'),
           ('pressure', 'PRESSURE', 'hPa'), ('rainfall', 'RAIN', 'mm'),
           ('wind_direction', 'WIND_DIRECTION', '度'), ('wind_speed', 'WIND_VELOCITY', 'm/s')]
EVENTS = {
    'breaker_signal': ('SG_DEV_DBREAKER_H_PSIGNAL', 'OCCUR_TIME', 'DBREAKER_ID', 'SIGNAL_VAL'),
    'breaker_change': ('SG_DEV_DBREAKER_H_SCHANGE', 'OCCUR_TIME', 'ID', 'STATUS_VALUE'),
    'transformer_outage': ('SG_DEV_DPWRTRANSFM_H_OUTAGE', 'POWER_OFF_ST', 'ID', None),
}
ZONE = ZoneInfo('Asia/Shanghai')


class Observations:
    def __init__(self, backend, schema='SG_DATACENTER'):
        self.backend, self.schema = backend, schema

    def _window(self, pattern, time_field, start_time, end_time, filters, max_records):
        start, end = validate_window(start_time, end_time)
        if end - start > timedelta(days=31):
            raise ValueError('Observation windows must not exceed 31 days')
        if type(max_records) is not int or not 1 <= max_records <= 1000:
            raise ValueError('max_records must be 1..1000')
        tables = {t.key.casefold(): t for t in self.backend._catalog()}
        rows, missing = [], []
        for year in range(start.astimezone(ZONE).year, (end.astimezone(ZONE)-timedelta(microseconds=1)).year+1):
            name = self.schema + '.' + pattern + '_' + str(year)
            if name.casefold() not in tables:
                missing.append(name)
                continue
            left = max(start.astimezone(ZONE), datetime(year,1,1,tzinfo=ZONE))
            right = min(end.astimezone(ZONE), datetime(year+1,1,1,tzinfo=ZONE))
            selected = {**filters, time_field: {'op': 'range', 'value': [
                left.replace(tzinfo=None).isoformat(sep=' ', timespec='microseconds'),
                right.replace(tzinfo=None).isoformat(sep=' ', timespec='microseconds')]}}
            offset = 0
            while True:
                page = self.backend.query_records(name, filters=selected,
                    limit=min(self.backend.max_rows, max_records), offset=offset)
                rows.extend((name, r) for r in page['rows'])
                if len(rows) > max_records or (len(rows) == max_records and page['next_offset'] is not None):
                    raise SourceError('source_response_limit',
                        f'Observation result exceeded max_records={max_records}. The published maximum is 1000 and the window maximum is 31 days. Raise max_records up to 1000, or narrow the window, source or object. Do not reduce max_records as the correction.')
                if page['next_offset'] is None:
                    break
                if not page['stable_ordering']:
                    raise SourceError('source_order_ambiguous', 'Observation pagination requires a unique key')
                offset = page['next_offset']
        return rows, missing

    def weather(self, object_ref, start_time, end_time, source_id=None, max_records=500):
        if not isinstance(object_ref, dict) or object_ref.get('object_type') != 'grid':
            raise ValueError('Weather observations require a grid object_ref')
        detail = BusinessObjects(self.backend, self.schema).get(object_ref)
        if detail['object'] is None:
            raise SourceError('object_not_found', 'Weather grid identity did not resolve')
        filters = {'ID': object_ref['object_id']}
        if source_id is not None:
            filters['DATASOURCE_ID'] = source_id
        rows, missing = self._window('SG_CON_PWRGRID_H_WEATHERLIVE', 'DATE_TIME', start_time, end_time, filters, max_records)
        observations = [{'time': str(r['DATE_TIME']), 'timezone': 'Asia/Shanghai', 'source_id': r['DATASOURCE_ID'],
            'metrics': {key: {'source_value': r.get(field), 'unit': unit, 'source_field': field, 'source_field_present': field in r} for key, field, unit in WEATHER},
            'source_evidence': {'table': table, 'object_id': r['ID']}} for table, r in rows]
        return {'object': detail['object'], 'observations': observations, 'missing_tables': missing,
                'coverage_complete': False, 'association': 'Explicit source grid ID; no nearest-station interpolation',
                'gaps': ([{'reason': 'annual_table_missing', 'message': ', '.join(missing)}] if missing else []) +
                        ([] if rows else [{'reason': 'no_observations', 'message': 'No weather records matched this window'}]),
                'limitations': ['Source temperature unit is 度; no Celsius conversion inferred',
                    'Rain accumulation period and station aggregation method are unconfirmed', 'Sources are kept separate; null is not zero']}

    def summarize_days(self, object_refs, start_time, end_time, source_id=None):
        """Daily max/average temperature and rainfall for grids already discovered by region tools."""
        if not isinstance(object_refs, list) or not 1 <= len(object_refs) <= 40 or len(object_refs) != len({r.get('object_id') for r in object_refs if isinstance(r, dict)}):
            raise ValueError('object_refs must contain 1..40 distinct grid references')
        start, end = validate_window(start_time, end_time)
        if end - start > timedelta(days=31):
            raise ValueError('Observation windows must not exceed 31 days')
        if source_id is not None and (not isinstance(source_id, str) or not source_id or len(source_id) > 256):
            raise ValueError('source_id must be a nonempty string up to 256 characters')
        directory = BusinessObjects(self.backend, self.schema)
        resolved, unresolved, identifiers = [], [], []
        for ref in object_refs:
            if not isinstance(ref, dict) or ref.get('object_type') != 'grid':
                raise ValueError('Weather daily summary requires grid object_refs from region or object tools')
            detail = directory.get(ref)
            if detail['object'] is None:
                unresolved.append(ref['object_id'])
                continue
            resolved.append(detail['object'])
            identifiers.append(ref['object_id'])
        tables = {t.key.casefold(): t for t in self.backend._catalog()}
        days, missing = [], []
        if identifiers:
            years = range(start.astimezone(ZONE).year, (end.astimezone(ZONE) - timedelta(microseconds=1)).year + 1)
            for year in years:
                name = self.schema + '.SG_CON_PWRGRID_H_WEATHERLIVE_' + str(year)
                table = tables.get(name.casefold())
                if table is None:
                    missing.append(name)
                    continue
                left = max(start.astimezone(ZONE), datetime(year, 1, 1, tzinfo=ZONE)).replace(tzinfo=None).isoformat(sep=' ', timespec='microseconds')
                right = min(end.astimezone(ZONE), datetime(year + 1, 1, 1, tzinfo=ZONE)).replace(tzinfo=None).isoformat(sep=' ', timespec='microseconds')
                days.extend(self._daily_weather(table, identifiers, left, right, source_id))
        silent = [item for item in identifiers if item not in {day['object_id'] for day in days}]
        gaps = ([{'reason': 'object_not_found', 'message': ', '.join(unresolved)}] if unresolved else [])
        gaps += ([{'reason': 'annual_table_missing', 'message': ', '.join(missing)}] if missing else [])
        gaps += ([{'reason': 'no_observations', 'message': ', '.join(silent)}] if silent else [])
        return {'timezone': 'Asia/Shanghai', 'objects': resolved, 'days': days, 'missing_tables': missing,
                'unresolved_object_ids': unresolved, 'coverage_complete': False,
                'association': 'Explicit grid IDs from object or region tools; ID prefixes are not regions',
                'gaps': gaps,
                'limitations': ['Daily buckets are Asia/Shanghai calendar dates taken from stored DATE_TIME text',
                    'Null and non-numeric source values are missing, not zero',
                    'Sources stay separate; no spatial interpolation or causal claim',
                    'Rain accumulation period is unconfirmed', 'Temperature unit remains 度']}

    def _daily_weather(self, table, identifiers, left, right, source_id):
        from grid_database.database.drivers import quote
        def numeric(column):
            quoted = quote(column)
            return (f'CASE WHEN {quoted} IS NOT NULL AND TRIM({quoted}) != \'\' '
                    f'AND TRIM({quoted}) NOT GLOB \'*[^0-9.+-]*\' AND TRIM({quoted}) GLOB \'*[0-9]*\' '
                    f'THEN CAST(TRIM({quoted}) AS REAL) END')
        temperature, rainfall = numeric('TEMPERATURE'), numeric('RAIN')
        marks = ','.join('?' for _ in identifiers)
        source_sql = ''
        parameters = [*identifiers, left, right]
        if source_id is not None:
            source_sql = ' AND ' + quote('DATASOURCE_ID') + ' = ?'
            parameters.append(source_id)
        sql = (f'SELECT {quote("ID")} AS ID, {quote("DATASOURCE_ID")} AS DATASOURCE_ID, '
               f'substr({quote("DATE_TIME")}, 1, 10) AS OBSERVED_DATE, COUNT(*) AS OBSERVATION_COUNT, '
               f'MAX({temperature}) AS TEMPERATURE_MAX, AVG({temperature}) AS TEMPERATURE_AVG, COUNT({temperature}) AS TEMPERATURE_OBSERVED, '
               f'SUM({rainfall}) AS RAINFALL_SUM, COUNT({rainfall}) AS RAINFALL_OBSERVED '
               f'FROM {table.physical} WHERE {quote("ID")} IN ({marks}) '
               f'AND {quote("DATE_TIME")} >= ? AND {quote("DATE_TIME")} < ?{source_sql} '
               f'GROUP BY 1, 2, 3 ORDER BY 3, 1, 2')
        with self.backend.driver.session() as session:
            rows = session.read(sql, parameters, 5000)
        if len(rows) == 5000:
            raise SourceError('source_response_limit', 'Daily weather summary exceeded 5000 object-source-day groups; narrow the grids or window')
        return [{'date': row['OBSERVED_DATE'], 'object_id': row['ID'], 'source_id': row['DATASOURCE_ID'],
                 'observation_count': int(row['OBSERVATION_COUNT']),
                 'temperature': {'max': row['TEMPERATURE_MAX'], 'average': row['TEMPERATURE_AVG'], 'unit': '度',
                                 'observed_count': int(row['TEMPERATURE_OBSERVED']),
                                 'missing_count': int(row['OBSERVATION_COUNT']) - int(row['TEMPERATURE_OBSERVED'])},
                 'rainfall': {'sum': row['RAINFALL_SUM'], 'unit': 'mm', 'observed_count': int(row['RAINFALL_OBSERVED']),
                              'missing_count': int(row['OBSERVATION_COUNT']) - int(row['RAINFALL_OBSERVED'])}} for row in rows]

    def events(self, event_type, start_time, end_time, device_id=None, feeder_id=None, source_id=None, max_records=500, time_selection='start'):
        if event_type not in EVENTS:
            raise ValueError('Unknown event_type; use breaker_signal, breaker_change or transformer_outage')
        if time_selection not in {'start','overlap'} or time_selection=='overlap' and event_type!='transformer_outage':
            raise ValueError('overlap selection is supported only for transformer_outage')
        pattern, time_field, device_field, state_field = EVENTS[event_type]
        filters = {}
        for field, value in [(device_field, device_id), ('FEEDER_ID', feeder_id), ('DATASOURCE_ID', source_id)]:
            if value is not None:
                if not isinstance(value, str) or not value or len(value) > 256:
                    raise ValueError('Event identifiers must be nonempty strings up to 256 characters')
                filters[field] = value
        if time_selection=='overlap':
            rows, missing = self._outage_overlap(start_time,end_time,filters,max_records)
        else:
            rows, missing = self._window(pattern, time_field, start_time, end_time, filters, max_records)
        from grid_database.domain.event_context import EventContext
        context=EventContext(self.backend,self.schema)
        events = []
        for table, row in rows:
            events.append({'event_type': event_type, 'device_id': row.get(device_field),
                'feeder_id': row.get('FEEDER_ID'), 'source_id': row.get('DATASOURCE_ID'),
                'occurred_at': row.get(time_field), 'timezone': 'Asia/Shanghai',
                'name': row.get('NAME'), 'state_or_signal_code': row.get(state_field) if state_field else None,
                'overlap_status': ('end_unknown_candidate' if row.get('POWER_OFF_ET') is None else 'overlap') if time_selection=='overlap' else None,
                'ended_at': row.get('POWER_OFF_ET'), 'source_event_id': row.get('EVENT_ID'),
                'reason_code': row.get('CHANGE_REASON'), 'function_code': row.get('FUNCTION_CODE'),
                'catalog_context':context.resolve(event_type,row.get(device_field),row.get('FEEDER_ID')),
                'source_evidence': {'table': table, 'record': row}})
        unresolved=sum(e['catalog_context']['device_status']!='resolved' or e['catalog_context']['feeder_status']!='resolved' for e in events)
        return {'events': events, 'missing_tables': missing, 'state_reconstructed': False,
                'gaps': ([{'reason': 'annual_table_missing', 'message': ', '.join(missing)}] if missing else []) +
                        [{'reason': 'event_coverage_unverified', 'message': 'Imported event records do not prove complete event history'}] +
                        ([{'reason':'event_catalog_identity_unresolved','message':str(unresolved)+' events have unresolved device or feeder directory identities'}] if unresolved else []),
                'selection': 'start < window_end and (end > window_start or end unknown)' if time_selection=='overlap' else 'Occurrence/start time in [start,end)',
                'limitations': ['Distribution equipment events only; device IDs are not transmission-model object references',
                               'Catalog running state is separate from event state; no missing identity is resolved by names or ID prefixes',
                               'No deduplication across sources or present-state inference; use summarize_distribution_outages for observed closed-interval unions']}

    def _outage_overlap(self, start_time, end_time, filters, max_records):
        import time
        start,end=validate_window(start_time,end_time)
        if end-start>timedelta(days=31) or type(max_records) is not int or not 1<=max_records<=1000:
            raise ValueError('Overlap query requires <=31 days and max_records 1..1000')
        left=start.astimezone(ZONE).replace(tzinfo=None).isoformat(sep=' ',timespec='microseconds')
        right=end.astimezone(ZONE).replace(tzinfo=None).isoformat(sep=' ',timespec='microseconds')
        prefix=self.schema+'.SG_DEV_DPWRTRANSFM_H_OUTAGE_'
        # Older imported partitions can contain outages that started before this window.
        tables=[t for t in self.backend._catalog() if t.key.startswith(prefix) and t.key[len(prefix):].isdigit()]
        deadline=time.monotonic()+30
        rows=[]
        for table in tables:
            for ending in [{'op':'gt','value':left},None]:
                selected={**filters,'POWER_OFF_ST':{'op':'lt','value':right},'POWER_OFF_ET':ending}
                offset=0
                while True:
                    if time.monotonic()>=deadline:
                        raise SourceError('source_timeout','Outage overlap query deadline exceeded')
                    page=self.backend.query_records(table.key,filters=selected,limit=min(max_records,self.backend.max_rows),offset=offset)
                    rows.extend((table.key,r) for r in page['rows'])
                    if len(rows)>max_records or len(rows)==max_records and page['next_offset'] is not None:
                        raise SourceError('source_response_limit','Too many outage candidates; narrow device/source/window')
                    if page['next_offset'] is None:
                        break
                    if not page['stable_ordering']:
                        raise SourceError('source_order_ambiguous','Outage paging requires a unique key')
                    offset=page['next_offset']
        missing=[prefix+str(year) for year in range(start.astimezone(ZONE).year,(end.astimezone(ZONE)-timedelta(microseconds=1)).year+1)
                 if not any(t.key==prefix+str(year) for t in tables)]
        return rows,missing
