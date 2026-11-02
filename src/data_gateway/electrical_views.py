"""Frozen, indexed electrical record streams with bounded reads and signed cursors."""
import base64
from collections import defaultdict
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
import uuid

from .electrical_structure import STREAMS, canonical, digest, model_baseline, source_structure
from .measurement import SourceError

from .electrical_overview import SCHEMA_V2, SUMMARY_STREAMS, overview

SCHEMA = 'gateway-electrical-view/1'


class FrozenViews:
    def __init__(self, root, max_bytes, ttl_seconds):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.max_bytes, self.ttl_seconds = max_bytes, ttl_seconds
        self.lock = threading.RLock()
        self.path_locks = {}
        secret_path = self.root / 'cursor.key'
        try:
            with secret_path.open('xb') as f:
                os.chmod(secret_path, 0o600)
                f.write(secrets.token_bytes(32))
        except FileExistsError:
            pass
        self.secret = secret_path.read_bytes()

    def _path_lock(self, path):
        with self.lock:
            return self.path_locks.setdefault(path, threading.RLock())

    @contextmanager
    def connection(self, path, readonly=True, create=True):
        try:
            con = (sqlite3.connect(path.as_uri() + ('?mode=ro' if readonly else '?mode=rw'), uri=True)
                   if readonly or not create else sqlite3.connect(path))
        except sqlite3.OperationalError:
            if not path.exists():
                raise SourceError('view_expired', 'Frozen view was evicted; reopen the model') from None
            raise
        try:
            yield con
        finally:
            con.close()

    def _path(self, revision):
        if not isinstance(revision, str) or not re.fullmatch('[a-f0-9]{64}', revision):
            raise SourceError('invalid_view_ref', 'Use a view reference returned by this gateway')
        return self.root / (revision + '.sqlite')

    @staticmethod
    def _view_ref(revision, target):
        # The reference is opaque to consumers; only the gateway parses this envelope.
        return revision + '.' + digest([SCHEMA, target])

    def _resolve(self, view_ref):
        if not isinstance(view_ref, str) or not re.fullmatch(r'[a-f0-9]{64}\.[a-f0-9]{64}', view_ref):
            raise SourceError('invalid_view_ref', 'Use a view reference returned by this gateway')
        path = self._path(view_ref.split('.')[0])
        if not path.exists():
            raise SourceError('view_expired', 'Frozen view is absent or evicted; open the model again')
        with self.connection(path) as c:
            header = json.loads(c.execute('SELECT value FROM metadata').fetchone()[0])
            row = c.execute('SELECT target FROM targets WHERE view_ref=?', (view_ref,)).fetchone()
        if header['expires_at'] <= time.time():
            raise SourceError('view_expired', 'Frozen view expired; open the model again')
        if row is None:
            raise SourceError('invalid_view_ref', 'Unknown view in this frozen model')
        return path, header, row[0]

    def describe(self, view_ref):
        path, header, target = self._resolve(view_ref)
        if header['schema'] == SCHEMA_V2:
            self._materialize(path, target)
        with self.connection(path) as c:
            counts = dict(c.execute('SELECT stream,total FROM counts WHERE target=?', (target,)))
        return {**header, 'state': 'ready', 'view_ref': view_ref, 'target': target or None,
                'streams': {s: {'total_count': counts.get(s, 0), 'read': {'tool': 'read_network_model_view',
                           'arguments': {'view_ref': view_ref, 'stream': s}}} for s in (STREAMS + SUMMARY_STREAMS if header['schema'] == SCHEMA_V2 else STREAMS)},
                'default_stream': 'summary_nodes' if counts.get('summary_nodes') else 'groups' if not target and header['representation'] == 'source_node_breaker' else 'devices',
                'closure': 'selected devices, composition dependencies, ports and referenced nodes; not a complete electrical network',
                'electrical_equivalence_performed': header['representation'] == 'calculation_bus_branch'}

    def publish(self, model, source, view_schema=SCHEMA):
        baseline = dict(model.get('baseline') or model_baseline(model, source))
        if model.get('source_cache'):
            baseline['source_cache'] = model['source_cache']
        streams = source_structure(model, source)
        if view_schema not in {SCHEMA, SCHEMA_V2}:
            raise SourceError('unsupported_schema', 'Use a discovered view schema')
        projection = overview(model, source, streams) if view_schema == SCHEMA_V2 else None
        return self.publish_streams(baseline, streams, view_schema=view_schema, projection=projection)

    def publish_streams(self, baseline, streams, representation='source_node_breaker', artifact_ref=None, view_schema=SCHEMA, projection=None):
        revision = digest([baseline['model_revision'], representation, artifact_ref, view_schema])
        path = self._path(revision)
        root_ref = self._view_ref(revision, '')
        with self._path_lock(path):
            if path.exists():
                try:
                    return self.describe(root_ref)
                except SourceError as exc:
                    if exc.reason != 'view_expired':
                        raise
                    path.unlink()
            header = {**baseline, 'schema': view_schema, 'representation': representation,
                      'artifact_ref': artifact_ref, 'frozen_at': time.time(),
                      'expires_at': time.time() + self.ttl_seconds,
                      'readiness': 'partial' if streams['issues'] else 'ready',
                      'readiness_scope': 'structural_records_only; not power_flow_or_optimization',
                      'issue_count': len(streams['issues']), 'coordinates': None}
            if projection is not None:
                header['overview_coverage'] = projection['coverage']
            temporary = self.root / (revision + '.' + uuid.uuid4().hex + '.building')
            try:
                with self.connection(temporary, False) as c:
                    c.executescript('''
                    CREATE TABLE metadata(value TEXT NOT NULL);
                    CREATE TABLE records(stream TEXT,id TEXT,payload TEXT,PRIMARY KEY(stream,id));
                    CREATE TABLE members(target TEXT,stream TEXT,id TEXT,PRIMARY KEY(target,stream,id));
                    CREATE TABLE targets(target TEXT PRIMARY KEY,view_ref TEXT UNIQUE);
                    CREATE TABLE counts(target TEXT,stream TEXT,total INTEGER,PRIMARY KEY(target,stream));
                    ''')
                    c.execute('INSERT INTO metadata VALUES(?)', (canonical(header),))
                    for stream, records in streams.items():
                        c.executemany('INSERT INTO records VALUES(?,?,?)',
                                      ((stream, r['id'], canonical(r)) for r in records))
                    c.execute('INSERT INTO targets VALUES(?,?)', ('', root_ref))
                    c.execute("INSERT INTO members SELECT '',stream,id FROM records")
                    self._memberships(c, streams, revision)
                    if projection is not None:
                        self._publish_projection(c, projection, revision)
                    c.execute('INSERT INTO counts SELECT target,stream,COUNT(*) FROM members GROUP BY target,stream')
                    c.commit()
                os.chmod(temporary, 0o600)
                with self.lock:
                    self._prune(temporary.stat().st_size)
                    temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
        return self.describe(root_ref)

    def _memberships(self, c, streams, revision):
        rows = {s: {r['id']: r for r in streams[s]} for s in STREAMS}
        owned = defaultdict(set)
        station_devices = defaultdict(set)
        parent_children = defaultdict(set)
        child_parent = {}
        for d in streams['devices']:
            owned[d['id']].add(('devices', d['id']))
            for station in d.get('station_refs', []):
                station_devices[station].add(d['id'])
                if station in rows['groups']:
                    owned[d['id']].add(('groups', station))
        for p in streams['ports']:
            owned[p['device_id']].add(('ports', p['id']))
        for edge in streams['connections']:
            port = rows['ports'][edge['port_id']]
            owned[port['device_id']].update([('connections', edge['id']), ('connectivity_nodes', edge['connectivity_node_id'])])
        for r in streams['device_relations']:
            owned[r['parent_id']].add(('device_relations', r['id']))
            if r['child_stream'] == 'devices':
                parent_children[r['parent_id']].add(r['child_id'])
                child_parent[r['child_id']] = r['parent_id']
                owned[r['child_id']].add(('device_relations', r['id']))
        subject_issues = defaultdict(set)
        for i in streams['issues']:
            subject_issues[i.get('subject_ref')].add(('issues', i['id']))
        targets = {d: {d} for d in rows['devices']}
        targets.update({g: station_devices[g] for g in rows['groups']})
        for target, initial in targets.items():
            chosen = set(initial)
            for d in list(chosen):
                if d in child_parent:
                    chosen.add(child_parent[d])
            for d in list(chosen):
                chosen.update(parent_children[d])
            members = set(subject_issues[None])
            if target in rows['groups']:
                members.add(('groups', target))
            for d in chosen:
                members.update(owned[d])
            for _, identifier in list(members):
                members.update(subject_issues[identifier])
            if target in rows['groups']:
                # Preserve all endpoints; identify external ports rather than inventing local ownership.
                for stream, identifier in list(members):
                    if stream != 'ports':
                        continue
                    port = rows['ports'][identifier]
                    owners = port.get('station_refs', [])
                    if target not in owners:
                        boundary = {'id': 'boundary:' + digest([target, identifier]), 'port_id': identifier,
                                    'device_id': port['device_id'], 'station_refs': owners,
                                    'source_station_ids': port.get('source_station_ids', []),
                                    'reason': 'outside_partition' if owners or port.get('source_station_ids') else 'ownership_unknown',
                                    'identity_retained': True}
                        c.execute('INSERT OR IGNORE INTO records VALUES(?,?,?)', ('boundaries', boundary['id'], canonical(boundary)))
                        members.add(('boundaries', boundary['id']))
            c.execute('INSERT INTO targets VALUES(?,?)', (target, self._view_ref(revision, target)))
            c.executemany('INSERT OR IGNORE INTO members VALUES(?,?,?)', ((target, s, i) for s, i in members))

    def _publish_projection(self, c, projection, revision):
        c.execute('CREATE TABLE projection_targets(target TEXT PRIMARY KEY,payload TEXT,materialized INTEGER)')
        for stream in SUMMARY_STREAMS:
            c.executemany('INSERT INTO records VALUES(?,?,?)',
                          ((stream,r['id'],canonical(r)) for r in projection[stream]))
            c.executemany('INSERT INTO members VALUES(?,?,?)',
                          (('',stream,i) for i in projection['root'][stream]))
        for target, definition in projection['targets'].items():
            c.execute('INSERT INTO targets VALUES(?,?)', (target,self._view_ref(revision,target)))
            c.execute('INSERT INTO projection_targets VALUES(?,?,0)', (target,canonical(definition)))

    def _materialize(self, path, target):
        # Only requested grid/edge targets get copies of record membership, never source rereads.
        with self.connection(path) as c:
            row = c.execute('SELECT materialized FROM projection_targets WHERE target=?', (target,)).fetchone()
            if row is None or row[0]:
                return
        with self._path_lock(path), self.connection(path, False, create=False) as c:
            row=c.execute('SELECT payload,materialized FROM projection_targets WHERE target=?',(target,)).fetchone()
            if row is None or row[1]:
                return
            c.execute('BEGIN IMMEDIATE')
            row=c.execute('SELECT payload,materialized FROM projection_targets WHERE target=?',(target,)).fetchone()
            if row[1]:
                c.rollback();return
            definition=json.loads(row[0])
            c.execute('CREATE TEMP TABLE chosen_targets(id TEXT PRIMARY KEY)')
            selected=definition['device_ids'] or definition['station_refs']
            c.executemany('INSERT OR IGNORE INTO chosen_targets VALUES(?)',((i,) for i in selected))
            c.execute("""INSERT OR IGNORE INTO members SELECT ?,m.stream,m.id FROM chosen_targets t
                         CROSS JOIN members m ON m.target=t.id WHERE m.stream NOT IN ('boundaries','summary_nodes','summary_edges')""",(target,))
            for stream in SUMMARY_STREAMS:
                c.executemany('INSERT OR IGNORE INTO members VALUES(?,?,?)',
                              ((target,stream,i) for i in definition[stream]))
            if definition['kind']=='grid':
                owners=set(definition['station_refs'])
                for (payload,) in c.execute("SELECT r.payload FROM members m JOIN records r ON r.stream=m.stream AND r.id=m.id WHERE m.target=? AND m.stream='ports'",(target,)).fetchall():
                    port=json.loads(payload)
                    if not owners.intersection(port.get('station_refs',[])):
                        boundary={'id':'boundary:'+digest([target,port['id']]),'port_id':port['id'],
                                  'device_id':port['device_id'],'station_refs':port.get('station_refs',[]),
                                  'source_station_ids':port.get('source_station_ids',[]),
                                  'reason':'outside_partition' if port.get('source_station_ids') else 'ownership_unknown',
                                  'identity_retained':True}
                        c.execute('INSERT OR IGNORE INTO records VALUES(?,?,?)',('boundaries',boundary['id'],canonical(boundary)))
                        c.execute('INSERT OR IGNORE INTO members VALUES(?,?,?)',(target,'boundaries',boundary['id']))
            c.execute('INSERT INTO counts SELECT target,stream,COUNT(*) FROM members WHERE target=? GROUP BY target,stream',(target,))
            c.execute('UPDATE projection_targets SET materialized=1 WHERE target=?',(target,))
            # Roll back oversized local indexes without evicting the model being expanded.
            pages=c.execute('PRAGMA page_count').fetchone()[0]*c.execute('PRAGMA page_size').fetchone()[0]
            others=sum(p.stat().st_size for p in self.root.glob('*.sqlite') if p!=path)
            if pages+others>self.max_bytes:
                c.rollback()
                raise SourceError('view_budget_exceeded','Expanded view exceeds configured index capacity')
            c.commit()

    def locate(self, view_ref, objects, expected_model_revision):
        from .business import OBJECTS
        from .electrical_structure import object_ref
        if not isinstance(objects, list) or not 1 <= len(objects) <= 100:
            raise SourceError('invalid_page_budget', 'Provide between 1 and 100 exact source identities')
        path, header, target = self._resolve(view_ref)
        if expected_model_revision != header['model_revision']:
            raise SourceError('revision_mismatch', 'Locate against the displayed model revision')
        if header['schema'] == SCHEMA_V2:
            self._materialize(path, target)
        results = []
        with self.connection(path) as c:
            for ref in objects:
                item = {'object_ref': ref, 'matches': []}
                results.append(item)
                if not isinstance(ref, dict) or not isinstance(ref.get('object_id'), str):
                    item['status'] = 'invalid_identity'
                    continue
                if ref.get('source_instance') != header['source_manifest']['source_instance']:
                    item['status'] = 'source_mismatch'
                    continue
                table = ref.get('table') or OBJECTS.get(ref.get('object_type'), (None, None))[1]
                if not isinstance(table, str):
                    item['status'] = 'unsupported_identity'
                    continue
                identifier = object_ref(ref['source_instance'], table, ref['object_id'])
                in_view = False
                for stream in ('devices', 'groups', 'ports', 'connectivity_nodes', 'summary_nodes'):
                    row = c.execute('SELECT payload FROM records WHERE stream=? AND id=?', (stream, identifier)).fetchone()
                    if row is None:
                        continue
                    record = json.loads(row[0])
                    member = c.execute('SELECT 1 FROM members WHERE target=? AND stream=? AND id=?', (target, stream, identifier)).fetchone()
                    in_view = in_view or bool(member)
                    local_target = record.get('device_id', identifier)
                    local = c.execute('SELECT view_ref FROM targets WHERE target=?', (local_target,)).fetchone()
                    local_ref = local[0] if local else self._view_ref(path.stem, '')
                    item['matches'].append({'element_id': identifier, 'stream': stream,
                        'source_ref': record.get('source_ref'), 'in_current_view': bool(member),
                        'local_view_ref': local_ref,
                        'read_action': {'tool': 'read_network_model_view',
                                        'arguments': {'view_ref': local_ref, 'stream': stream, 'limit': 1000}}})
                item['status'] = 'located' if in_view else 'outside_current_view' if item['matches'] else 'not_in_frozen_model'
        return {'view_ref': view_ref, 'model_revision': header['model_revision'],
                'source_snapshot_ref': header['source_snapshot_ref'], 'selection_ref': header['selection_ref'],
                'results': results, 'returned_count': len(results),
                'absence_semantics': 'Not in this frozen selection does not prove absence from the source database'}

    def child(self, parent_view_ref, target, expected_model_revision):
        path, header, parent = self._resolve(parent_view_ref)
        if not expected_model_revision or expected_model_revision != header['model_revision']:
            raise SourceError('revision_mismatch', 'Child request must match its parent model revision')
        with self.connection(path) as c:
            member = c.execute("SELECT 1 FROM members WHERE target=? AND stream IN ('devices','groups','summary_nodes','summary_edges') AND id=?",
                               (parent, target)).fetchone()
            row = c.execute('SELECT view_ref FROM targets WHERE target=?', (target,)).fetchone()
        if not member or not row:
            raise SourceError('invalid_target', 'Target is not an expandable member of the parent view')
        return self.describe(row[0])

    def _cursor(self, view_ref, stream, last):
        encoded = base64.urlsafe_b64encode(canonical([view_ref, stream, last]).encode()).decode().rstrip('=')
        return encoded + '.' + hmac.new(self.secret, encoded.encode(), hashlib.sha256).hexdigest()

    def _decode_cursor(self, cursor, view_ref, stream):
        try:
            if not isinstance(cursor, str) or len(cursor) > 2048:
                raise ValueError()
            encoded, signature = cursor.split('.')
            if not hmac.compare_digest(signature, hmac.new(self.secret, encoded.encode(), hashlib.sha256).hexdigest()):
                raise ValueError()
            ref, name, last = json.loads(base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)))
            if ref != view_ref or name != stream or not isinstance(last, str):
                raise ValueError()
            return last
        except (ValueError, TypeError, UnicodeError):
            raise SourceError('invalid_cursor', 'Cursor does not belong to this view and record stream') from None

    def read(self, view_ref, stream, cursor=None, limit=200):
        if stream not in STREAMS + SUMMARY_STREAMS:
            raise SourceError('unsupported_stream', 'Use a stream listed in the view manifest')
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise SourceError('invalid_page_budget', 'limit must be an integer between 1 and 1000')
        path, header, target = self._resolve(view_ref)
        if stream in SUMMARY_STREAMS and header['schema'] != SCHEMA_V2:
            raise SourceError('unsupported_stream', 'Summary streams require an opt-in v2 source view')
        if header['schema'] == SCHEMA_V2:
            self._materialize(path, target)
        last = self._decode_cursor(cursor, view_ref, stream) if cursor is not None else ''
        with self.connection(path) as c:
            values = c.execute('''SELECT r.payload FROM members m JOIN records r ON r.stream=m.stream AND r.id=m.id
                                  WHERE m.target=? AND m.stream=? AND m.id>? ORDER BY m.id LIMIT ?''',
                               (target, stream, last, limit + 1)).fetchall()
            count = c.execute('SELECT total FROM counts WHERE target=? AND stream=?', (target, stream)).fetchone()
        records = [json.loads(r[0]) for r in values[:limit]]
        next_cursor = self._cursor(view_ref, stream, records[-1]['id']) if len(values) > limit else None
        return {'schema': header['schema'], 'view_ref': view_ref, 'model_ref': header['model_ref'],
                'model_revision': header['model_revision'], 'source_snapshot_ref': header['source_snapshot_ref'],
                'selection_ref': header['selection_ref'], 'stream': stream, 'records': records,
                'returned_count': len(records), 'total_count': count[0] if count else 0,
                'next_cursor': next_cursor, 'complete': next_cursor is None}

    def _prune(self, incoming):
        if incoming > self.max_bytes:
            raise SourceError('view_budget_exceeded', 'Frozen model index exceeds configured capacity')
        files = sorted(self.root.glob('*.sqlite'), key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in files)
        for file in files:
            if total + incoming <= self.max_bytes:
                break
            with self.connection(file) as connection:
                header = json.loads(connection.execute('SELECT value FROM metadata').fetchone()[0])
            if header['expires_at'] > time.time():
                continue
            size = file.stat().st_size
            file.unlink()
            total -= size
        if total + incoming > self.max_bytes:
            raise SourceError('view_budget_exceeded', 'Capacity is occupied by unexpired views; increase capacity or wait for expiry')
