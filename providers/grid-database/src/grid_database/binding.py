"""Persisted grid-default database bindings and the active generation."""
import hashlib
import json
import sqlite3
from pathlib import Path

from data_gateway.atomic_files import atomic_write_json, file_lock


NOTES = ['2026年夏季窗口', 'SYN_扩展表', '分钟值由15分钟信号零阶保持']
BINDING_NAMES = ('dameng', 'sqlite', 'synthetic')
DAMENG_CONFIG = Path('config/gateway.database.dameng.json')
SQLITE_CONFIG = Path('config/gateway.database.sqlite.json')
SYNTHETIC_CONFIG = Path('config/gateway.database.synthetic.json')
REPORT_PATH = Path('docs/validation/synthetic-research-suite-20261111/report.json')
PROVIDER_DIR = Path('providers/grid-default')


def logical_sqlite_hash(path):
    """Same logical hash as the research acceptance report."""
    digest = hashlib.sha256()
    with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as db:
        names = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY 1")]
        for name in names:
            columns = [row[1] for row in db.execute(f'PRAGMA table_info("{name}")')]
            digest.update(name.encode())
            digest.update('\0'.join(columns).encode())
            order = ','.join(f'"{column}"' for column in columns)
            for row in db.execute(f'SELECT {order} FROM "{name}" ORDER BY {order}'):
                digest.update(repr(row).encode())
                digest.update(b'\n')
    return digest.hexdigest()


class BindingError(Exception):
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason
        self.message = message


class BindingStore:
    def __init__(self, state_dir, repo_root, *, dameng_config_path=None):
        self.state_dir = Path(state_dir)
        self.repo_root = Path(repo_root)
        self._dameng_fallback = Path(dameng_config_path).resolve() if dameng_config_path is not None else None
        self._bindings_path = self.state_dir / PROVIDER_DIR / 'bindings.json'
        self._active_path = self.state_dir / PROVIDER_DIR / 'active-binding.json'

    def _lock(self):
        return file_lock(self.state_dir / PROVIDER_DIR / 'binding.lock')

    def prepare(self, defaults=None):
        with self._lock():
            if not self._bindings_path.is_file():
                self._write_json(self._bindings_path, {'bindings': self._build_records()})
            if not self._active_path.is_file():
                name = defaults.get('name') if isinstance(defaults, dict) else None
                if not isinstance(name, str) or not name:
                    raise BindingError('binding_unavailable', '未指定默认绑定')
                self._write_json(self._active_path, {'name': name, 'generation': 1})

    def active(self):
        current = self._read_active()
        record = self._record(current['name'])
        if record is None:
            return self._view(self._unknown(current['name']), current['generation'])
        return self._view(record, current['generation'])

    def switch(self, name):
        with self._lock():
            current = self._read_active()
            record = self._record(name)
            if record is None or not record.get('available'):
                raise BindingError('binding_unavailable', self._message(name, record))
            generation = current['generation'] + 1
            self._write_json(self._active_path, {'name': name, 'generation': generation})
            return self._view(record, generation)

    def capture(self):
        current = self._read_active()
        record = self._record(current['name']) or self._unknown(current['name'])
        captured = {
            'name': current['name'],
            'generation': current['generation'],
            'driver': record.get('driver'),
            'source_id': record.get('source_id'),
            'origin': record.get('result_origin'),
            'source_nature': record.get('source_nature'),
            'source_notes': list(record.get('source_notes') or []),
            'available': bool(record.get('available')) and record.get('name') == current['name'],
            'schemas': list(record.get('schemas') or []),
            'snapshot_id': record.get('snapshot_id'),
            'data_path': record.get('data_path'),
            'metadata_path': record.get('metadata_path'),
            'credentials_file': record.get('credentials_file'),
            'jdbc_jar': record.get('jdbc_jar'),
            'timeout_seconds': record.get('timeout_seconds', 20),
            'max_rows': record.get('max_rows', 1000),
        }
        if not captured['available']:
            captured['unavailable_reason'] = record.get('unavailable_reason') or 'binding_unavailable'
        return captured

    def _record(self, name):
        stored = self._stored_record(name)
        if stored is None:
            stored = self._fresh(name)
        if stored is None:
            return None
        return self._recheck(stored)

    def _stored_record(self, name):
        stored = self._read_bindings()
        if stored is None:
            return None
        for record in stored:
            if isinstance(record, dict) and record.get('name') == name:
                return record
        return None

    def _fresh(self, name):
        if name == 'dameng':
            return self._dameng_record()
        if name == 'sqlite':
            return self._sqlite_record()
        if name == 'synthetic':
            return self._synthetic_record()
        return None

    def _build_records(self):
        return [self._fresh(name) for name in BINDING_NAMES]

    def _dameng_record(self):
        record = self._base('dameng', 'dameng', 'internal-service-copy', 'production', 'configured_database', [])
        status, config_path, database = self._database_section(self.repo_root / DAMENG_CONFIG)
        if status == 'missing' and self._dameng_fallback is not None:
            fb_status, fb_path, fb_db = self._database_section(self._dameng_fallback)
            if fb_status == 'ok' and fb_db.get('driver') == 'dameng':
                status, config_path, database = fb_status, fb_path, fb_db
        if status != 'ok':
            self._unavailable(record, 'config_missing' if status == 'missing' else 'config_invalid')
            return record
        self._copy_connection(record, config_path, database)
        credentials = record.get('credentials_file')
        if credentials and Path(credentials).is_file():
            self._available(record)
        else:
            self._unavailable(record, 'credentials_missing')
        return record

    def _sqlite_record(self):
        record = self._base('sqlite', 'sqlite', 'local-business-copy', 'snapshot', 'sqlite_snapshot', [])
        status, config_path, database = self._database_section(self.repo_root / SQLITE_CONFIG)
        if status != 'ok':
            self._unavailable(record, 'config_missing' if status == 'missing' else 'config_invalid')
            return record
        self._copy_connection(record, config_path, database)
        # Raw database.origin only. Absent means snapshot, not DatabaseConfig's source default.
        origin = database.get('origin') if isinstance(database, dict) else None
        record['result_origin'] = origin if isinstance(origin, str) and origin else 'snapshot'
        data_path, metadata_path = record.get('data_path'), record.get('metadata_path')
        if data_path and metadata_path and Path(data_path).is_file() and Path(metadata_path).is_file():
            self._available(record)
        else:
            self._unavailable(record, 'sqlite_files_missing')
        return record

    def _synthetic_record(self):
        record = self._base('synthetic', 'sqlite', 'synthetic-grid-library-v1', 'synthetic', 'synthetic_research', NOTES)
        record['schemas'] = ['SG_DATACENTER']
        return self._recheck_synthetic(record)

    def _recheck(self, record):
        record = dict(record)
        record['source_notes'] = list(record.get('source_notes') or [])
        name = record.get('name')
        if name == 'synthetic':
            if record.get('binding_source') == 'persisted_config':
                return self._recheck_pinned_synthetic(record)
            refreshed = self._base('synthetic', 'sqlite', 'synthetic-grid-library-v1', 'synthetic', 'synthetic_research', NOTES)
            refreshed['schemas'] = list(record.get('schemas') or ['SG_DATACENTER'])
            for key in ('snapshot_id', 'timeout_seconds', 'max_rows', 'jdbc_jar', 'binding_source'):
                if key in record:
                    refreshed[key] = record[key]
            return self._recheck_synthetic(refreshed)
        if name == 'dameng':
            if not record.get('credentials_file') and self._dameng_fallback is not None:
                return self._dameng_record()
            credentials = record.get('credentials_file')
            if credentials and Path(credentials).is_file():
                self._available(record)
            else:
                self._unavailable(record, record.get('unavailable_reason') or 'credentials_missing')
            return record
        if name == 'sqlite':
            data_path, metadata_path = record.get('data_path'), record.get('metadata_path')
            if data_path and metadata_path and Path(data_path).is_file() and Path(metadata_path).is_file():
                self._available(record)
            else:
                self._unavailable(record, record.get('unavailable_reason') or 'sqlite_files_missing')
            return record
        self._unavailable(record, 'binding_unknown')
        return record

    def _recheck_pinned_synthetic(self, record):
        if (record.get('driver') != 'sqlite' or record.get('result_origin') != 'synthetic'
                or record.get('source_nature') != 'synthetic_research'
                or not isinstance(record.get('source_id'), str) or not record['source_id']):
            self._unavailable(record, 'synthetic_config_invalid')
            return record
        for key in ('data_path', 'metadata_path'):
            path = record.get(key)
            if not isinstance(path, str) or not Path(path).is_absolute():
                self._unavailable(record, 'synthetic_config_invalid')
                return record
            if not Path(path).is_file():
                self._unavailable(record, 'suite_files_missing')
                return record
        self._available(record)
        return record

    def _recheck_synthetic(self, record):
        config_path = self.repo_root / SYNTHETIC_CONFIG
        if config_path.exists() or record.get('binding_source') == 'synthetic_config':
            record['binding_source'] = 'synthetic_config'
            status, path, database = self._database_section(config_path)
            if status != 'ok':
                self._unavailable(record, 'synthetic_config_missing' if status == 'missing' else 'synthetic_config_invalid')
                return record
            if database.get('driver') != 'sqlite' or database.get('origin') != 'synthetic':
                self._unavailable(record, 'synthetic_config_invalid')
                return record
            source_id = database.get('source_id', 'synthetic-config')
            notes = database.get('source_notes', [])
            if not isinstance(source_id, str) or not source_id.strip() or not isinstance(notes, list) or any(not isinstance(note, str) for note in notes):
                self._unavailable(record, 'synthetic_config_invalid')
                return record
            record['source_id'] = source_id
            record['source_notes'] = list(notes)
            self._copy_connection(record, path, database)
            if not all(record.get(key) and Path(record[key]).is_file() for key in ('data_path', 'metadata_path')):
                self._unavailable(record, 'suite_files_missing')
                return record
            self._available(record)
            return record
        # Compatibility for existing installations. New synthetic deployments use
        # an explicit runtime config; acceptance reports are not connection config.
        status, report = self._read_object(self.repo_root / REPORT_PATH)
        if status == 'missing':
            self._unavailable(record, 'report_missing')
            return record
        if status != 'ok':
            self._unavailable(record, 'report_invalid')
            return record
        directory = report.get('directory')
        if isinstance(directory, str) and directory:
            root = Path(directory)
            if not root.is_absolute():
                root = self.repo_root / root
            root = root.resolve()
            record['metadata_path'] = str((root / 'metadata.sqlite').resolve())
            record['data_path'] = str((root / 'data.sqlite').resolve())
        if report.get('status') != 'passed':
            self._unavailable(record, 'report_not_passed')
            return record
        if report.get('origin') != 'synthetic':
            self._unavailable(record, 'report_origin')
            return record
        metadata_path, data_path = record.get('metadata_path'), record.get('data_path')
        if not metadata_path or not data_path or not Path(metadata_path).is_file() or not Path(data_path).is_file():
            self._unavailable(record, 'suite_files_missing')
            return record
        # The acceptance script records logical hashes. Startup and switch do not scan the suite.
        self._available(record)
        return record

    def _database_section(self, path):
        status, payload = self._read_object(path)
        if status != 'ok':
            return status, path, None
        database = payload.get('database')
        if not isinstance(database, dict):
            return 'invalid', path, None
        return 'ok', path, database

    def _copy_connection(self, record, config_path, database):
        schemas = database.get('schemas')
        if isinstance(schemas, list):
            record['schemas'] = [item for item in schemas if isinstance(item, str)]
        snapshot = database.get('snapshot_id')
        if isinstance(snapshot, str):
            record['snapshot_id'] = snapshot
        timeout = database.get('timeout_seconds')
        if type(timeout) in {int, float}:
            record['timeout_seconds'] = timeout
        max_rows = database.get('max_rows')
        if type(max_rows) is int:
            record['max_rows'] = max_rows
        for key in ('data_path', 'metadata_path', 'credentials_file', 'jdbc_jar'):
            resolved = self._configured_path(config_path, database.get(key))
            if resolved is not None:
                record[key] = str(resolved)

    def _configured_path(self, config_path, value):
        if not isinstance(value, str) or not value:
            return None
        path = Path(value)
        if not path.is_absolute():
            path = config_path.parent / path
        return path.resolve()

    def _read_object(self, path):
        if not path.is_file():
            return 'missing', None
        try:
            payload = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return 'invalid', None
        if not isinstance(payload, dict):
            return 'invalid', None
        return 'ok', payload

    def _read_bindings(self):
        if not self._bindings_path.is_file():
            return None
        status, payload = self._read_object(self._bindings_path)
        if status != 'ok':
            return None
        bindings = payload.get('bindings')
        return bindings if isinstance(bindings, list) else None

    def _read_active(self):
        status, payload = self._read_object(self._active_path)
        if status != 'ok' or not isinstance(payload.get('name'), str) or type(payload.get('generation')) is not int:
            raise BindingError('binding_unavailable', '未保存活动绑定')
        return {'name': payload['name'], 'generation': payload['generation']}

    def _write_json(self, path, payload):
        atomic_write_json(path, payload, mode=0o600, indent=2, trailing_newline=True)

    def _base(self, name, driver, source_id, result_origin, source_nature, notes):
        return {
            'name': name,
            'driver': driver,
            'source_id': source_id,
            'result_origin': result_origin,
            'source_nature': source_nature,
            'source_notes': list(notes),
            'schemas': [],
            'snapshot_id': None,
            'data_path': None,
            'metadata_path': None,
            'credentials_file': None,
            'jdbc_jar': None,
            'timeout_seconds': 20,
            'max_rows': 1000,
            'available': False,
        }

    def _unknown(self, name):
        record = self._base(name, None, None, None, None, [])
        self._unavailable(record, 'binding_unknown')
        return record

    def _available(self, record):
        record['available'] = True
        record.pop('unavailable_reason', None)

    def _unavailable(self, record, reason):
        record['available'] = False
        record['unavailable_reason'] = reason

    def _view(self, record, generation):
        return {
            'name': record.get('name'),
            'generation': generation,
            'origin': record.get('result_origin'),
            'source_id': record.get('source_id'),
            'source_nature': record.get('source_nature'),
            'driver': record.get('driver'),
            'source_notes': list(record.get('source_notes') or []),
            'available': bool(record.get('available')),
        }

    def _message(self, name, record):
        reason = None if record is None else record.get('unavailable_reason')
        if reason:
            return f'{name} 绑定不可用：{reason}'
        return f'{name} 绑定不可用'
