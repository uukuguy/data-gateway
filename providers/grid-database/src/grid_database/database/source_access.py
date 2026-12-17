"""Paginated database metadata, independent of the data-reading backend."""
from data_gateway.contracts import result, gap
from data_gateway.source_errors import SourceError


class DatabaseSourceAccess:
    def __init__(self, backend):
        self.backend = backend

    def response(self, operation, function, **kwargs):
        provenance = {**self.backend.provenance(), 'metadata_origin': 'database:' + self.backend.driver.name}
        try:
            data = function(**kwargs)
            provenance.update(self.backend.provenance())
            gaps = []
            if operation in {'metric_sources', 'metric_availability'} and data.get('missing_tables'):
                scope = data.get('partition_scope', {})
                message = 'Annual partitions are missing. Sources cover only available partitions.'
                if scope:
                    message = ('当前映射所需年分区全部缺失。' if scope['all_requested_partitions_missing']
                               else '仅部分年份缺分区，保留其他年份的实际结果。')
                    message += '同一副本和版本下，停止对相同缺失表重复取数或缩窗重试。其他独立来源需另行核实。'
                gaps.append(gap('missing_annual_partition', message,
                                missing_tables=data['missing_tables'], **scope))
            if operation == 'metric_availability' and data.get('disconnected_tables'):
                gaps.append(gap('annual_partition_not_connected',
                                'Annual partitions are listed but not connected.',
                                disconnected_tables=data['disconnected_tables']))
            return result('partial' if gaps else 'ok', data, provenance=provenance, gaps=gaps,
                          calculation={'operation': operation, 'measurement_availability_verified': False})
        except ValueError:
            raise
        except SourceError as exc:
            return result('unavailable' if exc.reason in {'source_not_connected', 'snapshot_incomplete', 'binding_unavailable', 'coverage_index_unavailable'} else 'error',
                          gaps=[gap(exc.reason, str(exc), **getattr(exc, 'scope', {}))], provenance=provenance)
        except Exception:
            return result('error', gaps=[gap('database_read_error', 'Configured database could not be read')], provenance=provenance)

    def tables(self, refresh=False, schema=None, query='', limit=50, offset=0):
        return self.response('database_catalog', self.backend.list_tables,
                             refresh=refresh, schema=schema, query=query, limit=limit, offset=offset)

    def query(self, table, query='', filters=None, limit=20, offset=0):
        return self.response('database_records', self.backend.query_records,
                             table=table, query=query, filters=filters, limit=limit, offset=offset)
