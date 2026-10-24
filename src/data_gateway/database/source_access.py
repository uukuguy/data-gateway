"""Paginated database metadata, independent of the data-reading backend."""
from ..contracts import result, gap
from ..measurement import SourceError


class DatabaseSourceAccess:
    def __init__(self, backend):
        self.backend = backend

    def response(self, operation, function, **kwargs):
        provenance = {**self.backend.provenance(), 'metadata_origin': 'database:' + self.backend.driver.name}
        try:
            data = function(**kwargs)
            provenance.update(self.backend.provenance())
            return result('ok', data, provenance=provenance,
                          calculation={'operation': operation, 'measurement_availability_verified': False})
        except ValueError:
            raise
        except SourceError as exc:
            return result('unavailable' if exc.reason in {'source_not_connected', 'snapshot_incomplete'} else 'error',
                          gaps=[gap(exc.reason, str(exc))], provenance=provenance)
        except Exception:
            return result('error', gaps=[gap('database_read_error', 'Configured database could not be read')], provenance=provenance)

    def tables(self, refresh=False, schema=None, query='', limit=50, offset=0):
        return self.response('database_catalog', self.backend.list_tables,
                             refresh=refresh, schema=schema, query=query, limit=limit, offset=offset)

    def query(self, table, query='', filters=None, limit=20, offset=0):
        return self.response('source_metadata_query', self.backend.query_records,
                             table=table, query=query, filters=filters, limit=limit, offset=offset)

    def series(self, gateway, table, object_id, measurement_obj_id, measurement_id, start_time, end_time,
               source_id=None, interval_minutes=1, step_minutes=15, data_type=0,
               statistics=None, resolution='period', threshold=None, cache_mode='use', source_method=None):
        if gateway.database is None or data_type != 0 or source_method is not None:
            return result('unavailable', gaps=[gap('method_not_supported', 'Use the discovered native backend capabilities for this request')])
        matches = [m for m in gateway.catalog.settings.database_series if m.object_table and
                   m.object_table.rsplit('.',1)[-1].casefold() == table.rsplit('.',1)[-1].casefold() and
                   m.sample_seconds == interval_minutes*60 and (m.object_type is None or m.object_type == measurement_obj_id)]
        if len(matches) != 1:
            return result('unavailable', gaps=[gap('database_series_mapping_required', 'Choose an explicitly mapped source table/grain or use query_database_series')])
        return gateway.query_database_series(matches[0].id, object_id, measurement_id, start_time, end_time,
                    source_id, statistics, resolution, threshold, cache_mode)
