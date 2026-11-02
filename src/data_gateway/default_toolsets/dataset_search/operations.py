"""Data operations owned by this toolset."""
from ...contracts import gap, parse_time, result, validate_window

RECORD_TYPES = {'fault', 'disaster', 'maintenance', 'risk', 'demand_response', 'capacity', 'project', 'plan', 'forecast', 'constraint', 'operation'}

class Operations:
    def find_operation_data(self, query='', kind=None, include_unmapped=False):
        if kind is not None and kind not in {'timeseries', 'records', 'snapshot', 'documents'}:
            raise ValueError('unknown dataset kind')
        tokens = query.lower().split()
        matches = [self.catalog.describe(d) for d in self.catalog.datasets.values()
                   if (include_unmapped or d.backend != 'unavailable') and (kind is None or d.kind == kind) and
                   all(token in ' '.join([d.id, d.object_name, d.indicator, d.definition, *d.aliases]).lower() for token in tokens)]
        return result('ok' if matches else 'unavailable', matches,
                      [] if matches else [gap('metric_not_mapped', 'No catalog match; use a shorter object or indicator name')],
                      calculation={'operation': 'catalog_discovery', 'scope': 'gateway_configuration', 'upstream_catalog_discovered': False})


    def query_operation_records(self, record_type, object_name, start_time, end_time, limit=100, offset=0):
        if record_type not in RECORD_TYPES:
            raise ValueError('record_type must be one of: ' + ', '.join(sorted(RECORD_TYPES)))
        start, end = validate_window(start_time, end_time)
        def match(row):
            if row.get('object_name') != object_name:
                return False
            at = parse_time(row.get('start_time', row.get('time')))
            until = parse_time(row['end_time']) if row.get('end_time') else None
            return at < end and until > start if until else start <= at < end
        return self._local_query('records', lambda d: d.record_type == record_type and d.object_name == object_name, match, limit, offset)


    def search_operation_documents(self, query, object_name=None, limit=20, offset=0):
        if not query.strip():
            raise ValueError('query cannot be empty')
        tokens = query.lower().split()
        def match(row):
            if object_name and row.get('object_name') != object_name:
                return False
            if not all(key in row for key in ('title', 'text', 'source', 'locator')):
                raise ValueError('document requires title/text/source/locator')
            return all(t in (row['title'] + ' ' + row['text']).lower() for t in tokens)
        response = self._local_query('documents', lambda d: object_name is None or d.object_name == object_name, match, limit, offset)
        for row in response['data'] or []:
            text = row.pop('text')
            first = text.lower().find(tokens[0])
            begin = max(0, first - 200)
            row['excerpt'] = text[begin:begin + 1200]
            row['excerpt_start'] = begin
            row['excerpt_truncated'] = len(text) > len(row['excerpt'])
        return response

