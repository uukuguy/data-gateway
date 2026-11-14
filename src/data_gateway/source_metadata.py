"""Read source-native metadata snapshots. No business taxonomy or inferred units."""
import csv
from dataclasses import dataclass
import hashlib
import io
from pathlib import Path
import re
from typing import Protocol

from data_gateway.source_errors import SourceError


@dataclass(frozen=True)
class MetadataSnapshot:
    tables: dict
    version: str
    origin: str = 'csv_snapshot'


class MetadataProvider(Protocol):
    def snapshot(self, refresh: bool = False) -> MetadataSnapshot: ...


def sql_export_rows(text):
    """Read SQL-style single-quoted export fields, retaining literal 'NULL'."""
    fields, value = [], []
    quoted = inside = closed = False
    position = 0
    while position < len(text):
        char = text[position]
        if inside:
            if char == "'":
                if position+1 < len(text) and text[position+1] == "'":
                    value.append("'"); position += 2; continue
                inside, closed = False, True
            else:
                value.append(char)
        elif char in ',\r\n':
            token = ''.join(value) if quoted else ''.join(value).strip()
            fields.append(None if not quoted and token == 'NULL' else token)
            value, quoted, closed = [], False, False
            if char != ',':
                if char == '\r' and position+1 < len(text) and text[position+1] == '\n':
                    position += 1
                if fields != ['']:
                    yield fields
                fields = []
        elif char == "'" and not ''.join(value).strip() and not closed:
            value, quoted, inside = [], True, True
        elif closed:
            if not char.isspace():
                raise ValueError('Unexpected text after quoted export field')
        else:
            value.append(char)
        position += 1
    if inside:
        raise ValueError('Unterminated quoted export field')
    if value or fields or quoted:
        token = ''.join(value) if quoted else ''.join(value).strip()
        fields.append(None if not quoted and token == 'NULL' else token)
        yield fields


class CSVMetadataProvider:
    def __init__(self, config, root):
        self.config, self.root = config, Path(root)
        self._snapshot = None

    def snapshot(self, refresh=False):
        if self._snapshot is not None and not refresh:
            return self._snapshot
        directory = (self.root/self.config.directory).resolve()
        if not directory.is_dir():
            raise SourceError('metadata_not_connected', 'Configured source metadata directory does not exist')
        tables = {}
        version = hashlib.sha256()
        for path in sorted(directory.glob('*.csv')):
            if path.is_symlink() or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', path.stem):
                raise ValueError('Invalid metadata export filename')
            if path.stat().st_size > self.config.max_file_bytes:
                raise ValueError('Metadata export exceeds configured file limit')
            raw = path.read_bytes()
            stream = io.StringIO(raw.decode(self.config.encoding))
            columns = next(csv.reader([stream.readline()]))
            if not columns or len(set(columns)) != len(columns) or any(not c for c in columns):
                raise ValueError('Metadata export has empty or duplicate columns')
            iterator = sql_export_rows(stream.read()) if self.config.dialect == 'sql_export' else csv.reader(stream)
            rows = []
            primary = ['OBJ_ID','MEAS_ID'] if {'OBJ_ID','MEAS_ID'} <= set(columns) else ['ID'] if 'ID' in columns else []
            seen = set()
            for line, values in enumerate(iterator, 2):
                if len(values) != len(columns):
                    raise ValueError(f'{path.name} record {line}: incorrect column count')
                row = dict(zip(columns, values))
                if primary:
                    key = tuple(row[k] for k in primary)
                    if any(k is None or k == '' for k in key) or key in seen:
                        raise ValueError(f'{path.name} record {line}: empty or duplicate source key')
                    seen.add(key)
                rows.append(row)
                if len(rows) > self.config.max_rows:
                    raise ValueError('Metadata export exceeds configured row limit')
            digest = hashlib.sha256(raw).hexdigest()
            version.update(path.name.encode());version.update(digest.encode())
            tables[path.stem] = {'table':path.stem, 'columns':columns, 'primary_key':None, 'lookup_key_fields':primary,
                                'key_basis':'unique_in_loaded_export_not_database_constraint',
                                'value_encoding':'source_text_with_null',
                                'row_count':len(rows), 'sha256':digest, 'rows':rows, 'file':path.name}
        if not tables:
            raise SourceError('metadata_not_connected', 'No CSV metadata tables configured')
        snapshot = MetadataSnapshot(tables, version.hexdigest())
        self._snapshot = snapshot
        return snapshot


def select_table(snapshot, table):
    if table not in snapshot.tables:
        raise ValueError('Unknown source table; use list_source_tables first')
    return snapshot.tables[table]


def filter_rows(table, query='', filters=None):
    if not isinstance(filters or {}, dict) or any(k not in table['columns'] for k in (filters or {})):
        raise ValueError('Unknown source field in filters')
    if any(v is not None and not isinstance(v, str) for v in (filters or {}).values()):
        raise ValueError('Source filter values must be strings or null; preserve code leading zeroes')
    tokens = query.casefold().split()
    return [r for r in table['rows'] if all(r[k] == v for k,v in (filters or {}).items()) and
            all(token in ' '.join(str(v) for v in r.values() if v is not None).casefold() for token in tokens)]
