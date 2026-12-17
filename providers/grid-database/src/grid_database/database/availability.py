"""Actual per-object source record extents, distinct from sample continuity."""
from datetime import datetime, timezone
import time
from zoneinfo import ZoneInfo
from grid_database.database.drivers import quote
from data_gateway.source_errors import SourceError


def _span_slots(first, last, step, zone):
    """Count aligned record positions between two inclusive endpoints."""
    if 86400 % step:
        return None
    def endpoint(value):
        stamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=zone)
            if stamp.utcoffset() != stamp.replace(fold=1).utcoffset():
                return None
        else:
            stamp = stamp.astimezone(zone)
        seconds = stamp.hour * 3600 + stamp.minute * 60 + stamp.second
        if stamp.microsecond or seconds % step:
            return None
        return stamp.astimezone(timezone.utc)
    try:
        left, right = endpoint(first), endpoint(last)
    except (ValueError, OverflowError):
        return None
    if left is None or right is None or right < left:
        return None
    slots, remainder = divmod(int((right - left).total_seconds()), step)
    return None if remainder else slots + 1


def _calendar_year_bounds(item, year, step, zone):
    """Extend the inclusive extent to the half-open local partition year."""
    if item['record_span_slots'] is None:
        return None
    start = datetime(year, 1, 1)
    stop = datetime(year + 1, 1, 1)
    before = _span_slots(start, item['first_record_time'], step, zone)
    after = _span_slots(item['last_record_time'], stop, step, zone)
    if before is None or after is None or after < 2:
        return None
    leading, trailing = before - 1, after - 2
    return {
        'record_slots': leading + item['record_span_slots'] + trailing,
        'leading_missing_slots': leading,
        'trailing_missing_slots': trailing,
        'minimum_missing_slots': leading + item['minimum_missing_record_slots'] + trailing,
    }


def metric_availability(backend, mapping, object_id, measurement_id, start_year, end_year, source_id=None):
    if type(start_year) is not int or type(end_year) is not int or not 1900<=start_year<=end_year<=9998 or end_year-start_year>=10:
        raise ValueError('Specify 1..10 years in the range 1900..9998')
    if '{year}' not in mapping.table_pattern:
        raise ValueError('Annual availability requires an annual table mapping')
    if source_id is not None and mapping.source_column is None:
        raise ValueError('Mapping has no source selector')
    identity=backend.driver.cache_identity()
    deadline=time.monotonic()+60
    tables=backend._catalog()
    years=[]
    step = mapping.bucket_seconds if mapping.value_columns else mapping.sample_seconds
    zone = ZoneInfo(mapping.timezone)
    missing, disconnected = [], []
    for year in range(start_year,end_year+1):
        if time.monotonic()>=deadline:
            raise SourceError('source_timeout','Availability query deadline exceeded; reduce years')
        name=mapping.table_pattern.format(year=year)
        matches=[t for t in tables if name.casefold() in {t.key.casefold(),t.name.casefold()}]
        if not matches:
            missing.append(name)
            years.append({'year':year,'status':'partition_missing','sources':[]})
            continue
        if len(matches)!=1:
            raise SourceError('source_table_ambiguous','Annual source table is ambiguous')
        table=matches[0]
        if not table.available:
            disconnected.append(table.key)
            years.append({'year':year,'status':'partition_not_connected','sources':[]})
            continue
        fields={c['name']:c['data_type'] for c in backend.describe_table(table.key)['columns']}
        required=[mapping.object_column,mapping.measurement_column,mapping.time_column]+([mapping.source_column] if mapping.source_column else [])
        if any(f not in fields for f in required):
            raise SourceError('source_schema_changed','Annual table does not match the approved mapping')
        source=quote(mapping.source_column) if mapping.source_column else 'NULL'
        stamp=backend.driver.ordering(quote(mapping.time_column),fields[mapping.time_column])
        conditions=[backend.driver.comparison(quote(field),'=',fields[field]) for field in [mapping.object_column,mapping.measurement_column]]
        params=[object_id,measurement_id]
        if source_id is not None:
            conditions.append(backend.driver.comparison(source,'=',fields[mapping.source_column]))
            params.append(source_id)
        sql=f'SELECT {source} AS SOURCE_ID, COUNT(*) AS RECORD_COUNT, MIN({stamp}) AS FIRST_TIME, MAX({stamp}) AS LAST_TIME FROM {table.physical} WHERE '+ ' AND '.join(conditions)
        if mapping.source_column:
            sql+=' GROUP BY '+source+' ORDER BY '+source
        sql,bound=backend.driver.page(sql,params,101,0)
        with backend.driver.session() as session:
            rows=session.read(sql,bound,101)
        if len(rows)>100:
            raise SourceError('source_response_limit','More than 100 sources; select source_id')
        if time.monotonic()>=deadline:
            raise SourceError('source_timeout','Availability query deadline exceeded; reduce years')
        sources=[{'source_id':r['SOURCE_ID'],'record_count':int(r['RECORD_COUNT']),
            'first_record_time':r['FIRST_TIME'],'last_record_time':r['LAST_TIME']} for r in rows if int(r['RECORD_COUNT'])>0]
        for item in sources:
            slots = _span_slots(item['first_record_time'], item['last_record_time'], step, zone)
            item['record_span_slots'] = slots
            # Duplicate, null or off-grid rows cannot prove a slot is covered.
            item['minimum_missing_record_slots'] = None if slots is None else max(0, slots - item['record_count'])
            item['calendar_year_bounds'] = _calendar_year_bounds(item, year, step, zone)
        years.append({'year':year,'status':'records_found' if sources else 'no_matching_records',
            'source_table':table.key,'sources':sources})
    if identity!=backend.driver.cache_identity():
        raise SourceError('source_changed','Source changed while checking availability; retry')
    return {'years':years,'timezone':mapping.timezone,'native_sample_seconds':mapping.sample_seconds,
        'record_interval_seconds':step, 'scan_complete':not (missing or disconnected),
        'missing_tables':missing, 'disconnected_tables':disconnected,
        'record_layout':'wide_bucket' if mapping.value_columns else 'long_sample',
        'bucket_seconds':mapping.bucket_seconds if mapping.value_columns else None,
        'continuous_coverage_verified':False,'non_null_samples_verified':False,
        **({'partition_scope': dict(mapping_id=mapping.id, timezone=mapping.timezone,
                                    missing_years=[y['year'] for y in years if y['status']=='partition_missing'],
                                    all_requested_partitions_missing=len(missing)==len(years))}
           if missing and backend.driver.name == 'sqlite' else {}),
        **({'next_tool':'discover_metric_sources'} if len(missing)+len(disconnected)<len(years) else {}),
        'limitations':['This method filters by object and measurement. An annual index that starts with the time column cannot serve that predicate, so the year table may be scanned.',
                      'First/last refer to stored records, not first/last valid samples; wide values may all be null',
                      'minimum_missing_record_slots covers the record span only. calendar_year_bounds includes both edges of the local partition year and is null for unknown, unaligned or out-of-year endpoints. Zero minimum missing slots does not prove continuity or valid samples.',
                      'Partition year is a storage label; actual record times are returned without relabeling',
                      'A query on a live database is not a historical snapshot or publication-time guarantee']}
