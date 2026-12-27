"""Data operations owned by this toolset."""
from data_gateway.source_errors import SourceError
from data_gateway.contracts import gap, parse_time, result, validate_window

RECORD_TYPES = {'fault', 'disaster', 'maintenance', 'risk', 'demand_response', 'capacity', 'project', 'plan', 'forecast', 'constraint', 'operation'}

class Operations:
    def find_operation_data(self, query='', kind=None, include_unmapped=False):
        if kind is not None and kind not in {'timeseries', 'records', 'snapshot', 'documents'}:
            raise ValueError('unknown dataset kind')
        tokens = query.lower().split()
        candidates = [d for d in self.catalog.datasets.values()
                      if (include_unmapped or d.backend != 'unavailable') and (kind is None or d.kind == kind)]
        matches = [self.catalog.describe(d) for d in candidates
                   if all(token in ' '.join([d.id, d.object_name, d.indicator, d.definition, *d.aliases]).lower() for token in tokens)]
        # A multi-term miss is still a miss. Offer bounded configuration
        # hints only for a literal object name within this same filtered view.
        scope = {}
        if not matches and len(tokens) > 1 and kind in (None, 'timeseries'):
            alternatives = [d for d in candidates if d.kind == 'timeseries' and d.backend != 'unavailable'
                            and d.object_name.lower() in tokens]
            if alternatives:
                scope = {'match': 'object_only', 'catalog_candidates': [
                    {'data_ref': d.id, 'object_name': d.object_name, 'indicator': d.indicator,
                     'unit': d.unit, 'semantics_confirmed': d.semantics_confirmed} for d in alternatives[:8]],
                    'candidates_truncated': len(alternatives) > 8}
        return result('ok' if matches else 'unavailable', matches,
                      [] if matches else [gap('metric_not_mapped',
                          'No exact match. Check the object-only candidates against the requested metric and unit. '
                          'They are not observations.' if scope else 'No catalog match; use a shorter object or indicator name',
                          **scope)],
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


    def _local_query(self, kind, predicate, match, limit, offset):
        if not 1 <= limit <= 1000 or offset < 0:
            raise ValueError('limit must be 1..1000 and offset nonnegative')
        sources = [d for d in self.catalog.datasets.values() if d.kind == kind and predicate(d)]
        if not sources:
            return result('unavailable', gaps=[gap('source_not_connected', f'No configured {kind} source for this request')])
        rows, gaps, origins, failures = [], [], {}, 0
        for dataset in sources:
            if dataset.backend != 'local':
                gaps.append(gap('source_not_connected', 'Data source is not connected', dataset.id))
                continue
            try:
                values = self.catalog.load(dataset)
                if not isinstance(values, list):
                    raise ValueError('record source must be a list')
                matched = []
                for row in values:
                    if not isinstance(row, dict):
                        raise ValueError('record must be an object')
                    if match(row):
                        matched.append({**row, 'data_ref': dataset.id, 'origin': dataset.origin})
                rows.extend(matched)
                origins[dataset.id] = dataset.origin
                if matched and not dataset.semantics_confirmed:
                    gaps.append(gap('metadata_unconfirmed', 'Source metadata has not been confirmed', dataset.id))
            except (SourceError, OSError, ValueError, TypeError, KeyError, AttributeError):
                failures += 1
                gaps.append(gap('source_read_error', 'Configured source could not be read or validated', dataset.id))
        if not rows:
            return result('error' if failures else 'unavailable', gaps=gaps or [gap('no_records', 'No matching records')])
        return result('partial' if gaps else 'ok', rows[offset:offset + limit], gaps,
                      {'sources': origins, 'total_matches': len(rows), 'offset': offset,
                       'next_offset': offset + limit if offset + limit < len(rows) else None})
