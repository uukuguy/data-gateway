"""Bounded weather observations and distribution events; no state reconstruction."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from .business import BusinessObjects
from .contracts import validate_window
from .measurement import SourceError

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
                    raise SourceError('source_response_limit', 'Too many observations; narrow window or source/object selector')
                if page['next_offset'] is None:
                    break
                if not page['stable_ordering']:
                    raise SourceError('source_order_ambiguous', 'Observation pagination requires a unique key')
                offset = page['next_offset']
        return rows, missing

    def weather(self, object_ref, start_time, end_time, source_id=None, max_records=500):
        detail = BusinessObjects(self.backend, self.schema).get(object_ref)
        if object_ref['object_type'] != 'grid':
            raise ValueError('Weather observations currently require a grid object_ref')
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
        from .event_context import EventContext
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
