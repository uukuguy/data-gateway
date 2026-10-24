"""Explicit source-key requests reuse the gateway's shared series/statistics implementation."""
from copy import copy
import hashlib
import json

from ..catalog import Catalog
from ..contracts import Dataset, result, gap


def query_series(gateway, mapping_id, object_id, measurement_id, start_time, end_time,
                 source_id=None, statistics=None, resolution='period', threshold=None, cache_mode='use'):
    if gateway.database is None:
        return result('unavailable', gaps=[gap('source_not_connected', 'Database data access is not enabled')])
    mapping = next((m for m in gateway.catalog.settings.database_series if m.id == mapping_id), None)
    if mapping is None:
        raise ValueError('Choose a discovered database series mapping')
    object_row, measure_row, unit = None, None, None
    metadata = gateway.metadata_database
    metadata_verified = False
    if metadata is not None and mapping.object_table and mapping.object_type:
        try:
            desc = metadata.describe_table(mapping.object_table)
            fields = {c['name'] for c in desc['columns']}
            projection = [n for n in ['ID', 'NAME', 'NAME_CHN', 'PARENT_ID'] if n in fields]
            objects = metadata.query_records(mapping.object_table, columns=projection, filters={'ID': object_id}, limit=2)['rows']
            measures = metadata.query_records('SG_SYS_MEAS_B', filters={'OBJ_ID': mapping.object_type, 'MEAS_ID': measurement_id}, limit=2)['rows']
            if len(objects) == len(measures) == 1:
                object_row, measure_row = objects[0], measures[0]
                kinds = metadata.query_records('SG_DIC_MEASTYPE', filters={'CODE': str(measure_row['MEAS_TYPE'])}, limit=2)['rows']
                unit = kinds[0].get('DIMENSION') if len(kinds) == 1 else None
                metadata_verified = bool(unit and (object_row.get('NAME') or object_row.get('NAME_CHN')) and (measure_row.get('DESCR') or measure_row.get('NAME_CHN')))
        except Exception:
            # Exact-key reads remain possible when metadata is incomplete; never invent a label/unit.
            metadata_verified = False
    identity = {'source': gateway.database.source_id, 'mapping': mapping.model_dump(mode='json'),
                'object': object_id, 'measurement': measurement_id, 'source_id': source_id,
                'metadata_source': metadata.source_id if metadata else None,
                'metadata_identity': metadata.driver.cache_identity() if metadata else None}
    ref = 'database.' + hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:24]
    dataset = Dataset(id=ref, backend='database', origin=gateway.catalog.settings.database.origin, database_mapping=mapping.id, object_id=object_id,
                      measurement_id=measurement_id, source_id=source_id, sample_seconds=mapping.sample_seconds,
                      object_name=(object_row or {}).get('NAME') or (object_row or {}).get('NAME_CHN') or f'Source object {object_id}',
                      indicator=(measure_row or {}).get('NAME_CHN') or f'Source measurement {measurement_id}',
                      definition=(measure_row or {}).get('DESCR') or 'Source definition has not been confirmed',
                      unit=unit, semantics_confirmed=metadata_verified,
                      metadata_source=metadata.source_id if metadata else None,
                      data_revision=gateway.database.snapshot_id)
    settings = gateway.catalog.settings.model_copy(update={'datasets': [dataset]})
    temporary = copy(gateway)
    temporary.catalog = Catalog(settings, gateway.catalog.root)
    if statistics is None:
        response = temporary.get_operation_series(ref, start_time, end_time)
        actual = response
    else:
        response = temporary.get_operation_statistics([{'data_ref': ref, 'start_time': start_time, 'end_time': end_time,
                    'statistics': statistics, 'resolution': resolution, 'threshold': threshold}], cache_mode=cache_mode)
        actual = response['data'][0]['result'] if response.get('data') else response
    for target in [response] if actual is response else [response, actual]:
        target['provenance'].update(gateway.database.provenance())
        target['provenance'].update(database_mapping=mapping.id, source_object_id=object_id,
                                    source_measurement_id=measurement_id, source_id=source_id, unit=unit,
                                    metadata_semantics_verified=metadata_verified,
                                    source_sample_seconds=mapping.sample_seconds,
                                    numeric_representation='float64 statistics; exact source_value available from raw series/record queries')
    return response
