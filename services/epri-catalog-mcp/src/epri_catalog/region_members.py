"""Resolve approved business scopes against source hierarchy, without inferring geography."""
from collections import defaultdict
import hashlib
import json
import time

from .errors import SourceError
from .regions import resolve_region_scope


class RegionMembers:
    def __init__(self, backend, schema='SG_DATACENTER', max_catalog_rows=50000, timeout=120, *,
                 service_instance=None, data_environment='unknown'):
        self.service_instance = service_instance
        self.data_environment = data_environment
        self.backend, self.schema = backend, schema
        self.max_catalog_rows, self.timeout = max_catalog_rows, timeout

    def _batches(self, table):
        columns = ['ID', 'NAME', 'PARENT_ID']
        if self.backend.driver.name == 'sqlite':
            yield from self.backend.sqlite_ordered_batches(table, columns, self.max_catalog_rows)
            return
        offset = 0
        while True:
            page = self.backend.query_records(table, columns=columns,
                                              limit=min(1000, self.backend.max_rows), offset=offset)
            if not page['stable_ordering']:
                raise SourceError('region_order_unverified', 'Region hierarchy requires a unique source ordering key')
            yield page['rows']
            offset = page['next_offset']
            if offset is None:
                return

    def query(self, scope, limit=50, offset=0, expected_scope_ref=None):
        if type(limit) is not int or not 1 <= limit <= 500 or type(offset) is not int or offset < 0:
            raise ValueError('limit must be 1..500; offset must be nonnegative')
        explicit = isinstance(scope, dict)
        if explicit:
            if set(scope)!={'source_instance','object_type','object_id'} or scope['source_instance']!=self.backend.source_id or scope['object_type']!='grid':
                raise ValueError('Use a grid object_ref from this source')
            if not isinstance(scope['object_id'],str) or not scope['object_id'] or len(scope['object_id'])>256:
                raise ValueError('Invalid source grid identifier')
            definition = None
        else:
            definition = resolve_region_scope(scope)
        deadline = time.monotonic() + self.timeout
        identity = self.backend.driver.cache_identity()
        table = self.schema + '.SG_CON_PWRGRID_B'
        try:
            self.backend._table(table)
        except ValueError as exc:
            raise SourceError('region_source_missing', 'Source grid hierarchy is not discovered') from exc
        rows, children = {}, defaultdict(list)
        for batch in self._batches(table):
            if time.monotonic() >= deadline:
                raise SourceError('source_timeout', 'Region hierarchy query deadline exceeded')
            for row in batch:
                identifier = row['ID']
                if not isinstance(identifier, str) or not identifier or identifier in rows:
                    raise SourceError('region_identity_ambiguous', 'Grid identifier is missing or duplicated')
                rows[identifier] = row
                if len(rows) > self.max_catalog_rows:
                    raise SourceError('region_catalog_limit', 'Region directory exceeds query budget')
                children[row['PARENT_ID']].append(identifier)
        if identity != self.backend.driver.cache_identity():
            raise SourceError('region_source_changed', 'Source changed while reading hierarchy; retry against one snapshot')
        if explicit:
            root = scope['object_id']
            cursor, ancestors = root, set()
            while cursor != '0101990100':
                if cursor in ancestors:
                    raise SourceError('region_hierarchy_cycle','Source ancestor chain contains a cycle')
                if cursor not in rows:
                    raise SourceError('region_outside_state_grid','Explicit grid does not resolve under the State Grid root')
                ancestors.add(cursor)
                cursor = rows[cursor]['PARENT_ID']
            if cursor not in rows or rows[cursor]['NAME']!='国家电网':
                raise SourceError('region_binding_mismatch','State Grid root is missing or changed')
            definition = {'scope_id':'source-grid:'+root, 'name':rows[root]['NAME'],
                'definition_version':'source-subtree-v1', 'definition_authority':'verified_source_parent_chain',
                'source_root_grid_id':root, 'members':[], 'statistical_basis':None,
                'membership_rule':'source_grid_descendants', 'data_coverage_verified':False}
            roots = {root: rows[root]['NAME']}
        else:
            roots = ({definition['source_root_grid_id']: '国家电网'} if definition['source_root_grid_id'] else
                     {m['source_grid_id']: m['name'] + '电网' for m in definition['members']})
        for identifier, expected_name in roots.items():
            if identifier not in rows:
                raise SourceError('region_root_missing', 'Approved scope root is absent from this source')
            if rows[identifier]['NAME'] != expected_name:
                raise SourceError('region_binding_mismatch', 'Source root name differs from approved business binding')
        selected, active = set(), set()
        for root in roots:
            stack = [(root, False)]
            while stack:
                if time.monotonic() >= deadline:
                    raise SourceError('source_timeout', 'Region expansion deadline exceeded')
                identifier, leaving = stack.pop()
                if leaving:
                    active.remove(identifier)
                    selected.add(identifier)
                    continue
                if identifier in active:
                    raise SourceError('region_hierarchy_cycle', 'Selected hierarchy contains a cycle')
                if identifier in selected:
                    continue
                active.add(identifier)
                stack.append((identifier, True))
                stack.extend((child, False) for child in sorted(children[identifier], reverse=True))
        members = [rows[i] for i in sorted(selected)]
        provenance = self.backend.provenance()
        fingerprint = {'source_instance': self.backend.source_id, 'source_snapshot': provenance['metadata_snapshot'],
                       'service_instance': self.service_instance, 'data_environment': self.data_environment,
                       'definition_version': definition['definition_version'], 'scope_id': definition['scope_id'],
                       'members': members}
        scope_ref = 'region-scope:' + hashlib.sha256(json.dumps(fingerprint, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if expected_scope_ref is not None and expected_scope_ref != scope_ref:
            raise SourceError('region_scope_changed', 'Scope reference differs; restart paging against the current definition and source')
        return {'definition': definition, 'scope_ref': scope_ref, 'source_instance': self.backend.source_id,
                'source_snapshot': provenance['metadata_snapshot'], 'root_grid_ids': list(roots),
                'total_members': len(members),
                'members': [{'object_ref': {'source_instance': self.backend.source_id, 'object_type': 'grid', 'object_id': r['ID']},
                             'name': r['NAME'], 'source_parent_id': r['PARENT_ID'],
                             'source_evidence': {'table': table, 'key': {'ID': r['ID']}, 'relationship_field': 'PARENT_ID'}}
                            for r in members[offset:offset + limit]],
                'next_offset': offset + limit if offset + limit < len(members) else None,
                'directory_membership_verified': True, 'operating_status_verified': False,
                'historical_membership_verified': False, 'measurement_coverage_verified': False,
                'model_completeness_verified': False,
                'limitations': ['Only source directory membership, not disjoint statistical regions or electrical connectivity',
                               'Source inactive/obsolete records are retained; active membership rules are not inferred',
                               'Pass expected_scope_ref on subsequent pages to reject definition/member changes']}
