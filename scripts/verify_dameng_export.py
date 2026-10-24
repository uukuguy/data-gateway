#!/usr/bin/env python3
"""Verify a synchronized Dameng export entirely offline; never connect to the source."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        while block := stream.read(4 * 1024 * 1024):
            value.update(block)
    return value.hexdigest()


def local_file(directory, name):
    if not isinstance(name, str) or not name or Path(name).name != name or '/' in name or '\\' in name or name in {'.', '..'}:
        raise ValueError('Invalid export filename')
    path = directory / name
    if not path.is_file() or path.is_symlink():
        raise ValueError('Missing export file: ' + name)
    return path


def verify_table(directory, cache):
    """Hash every file and decode representative rows; cache is keyed by expected hash/stat."""
    marker = directory / 'table.json'
    if not marker.exists():
        return None
    meta = json.loads(marker.read_text())
    schema_path = local_file(directory, 'schema.json')
    schema = json.loads(schema_path.read_text())
    columns = schema['columns']
    sums = {}
    for line in local_file(directory, 'SHA256SUMS').read_text().splitlines():
        checksum, name = line.split('  ', 1)
        if name in sums or len(checksum) != 64:
            raise ValueError('Malformed checksum list')
        sums[name] = checksum
    names = {'schema.json'}
    chunk_rows = 0
    compressed_bytes = 0
    for chunk in meta['chunks']:
        name = chunk['file']
        if name in names or sums.get(name) != chunk['sha256']:
            raise ValueError('Duplicate chunk or inconsistent checksum')
        names.add(name)
        path = local_file(directory, name)
        if path.stat().st_size != chunk['bytes']:
            raise ValueError('Compressed size mismatch: ' + name)
        if type(chunk['rows']) is not int or chunk['rows'] <= 0:
            raise ValueError('Invalid chunk row count')
        chunk_rows += chunk['rows']
        compressed_bytes += chunk['bytes']
    if names != set(sums):
        raise ValueError('Checksum file coverage mismatch')
    for name, checksum in sums.items():
        path = local_file(directory, name)
        stat = path.stat()
        key = str(path.resolve())
        stamp = [stat.st_size, stat.st_mtime_ns, checksum]
        if cache.get(key) != stamp:
            if digest(path) != checksum:
                raise ValueError('SHA256 mismatch: ' + name)
            cache[key] = stamp
    if chunk_rows != meta['rows']:
        raise ValueError('Table/chunk row total mismatch')
    # Full file hashes plus representative offline decoding; this is not a full JSON reparse.
    for chunk in meta['chunks']:
        with gzip.open(directory / chunk['file'], 'rt', encoding='utf-8') as stream:
            for _ in range(min(3, chunk['rows'])):
                line = stream.readline()
                if not line:
                    raise ValueError('Empty or truncated chunk')
                row = json.loads(line)
                if not isinstance(row, list) or len(row) != len(columns) or not all(v is None or isinstance(v, str) for v in row):
                    raise ValueError('Row/column or lossless string encoding mismatch')
    return {'status': 'verified', 'rows': meta['rows'], 'chunks': len(meta['chunks']),
            'compressed_bytes': compressed_bytes, 'columns': len(columns)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('--workers', type=int, default=4, choices=range(1, 17))
    args = parser.parse_args()
    root = args.snapshot.resolve()
    expected = list(csv.DictReader((root / 'export-scope.csv').open()))
    cache_path = root / 'verification-cache.json'
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    errors = []
    verified = []
    status = json.loads((root / 'data/export-status.json').read_text())
    if not status.get('complete') or status.get('limited_trial') or status.get('failed_tables') != 0:
        errors.append({'reason': 'remote_export_incomplete_or_limited'})

    def one(item):
        key = item['schema'] + '.' + item['table']
        directory = root / 'data' / key
        try:
            value = verify_table(directory, cache)
            if value is None:
                raise ValueError('Table completion marker missing')
            marker = json.loads((directory / 'table.json').read_text())
            if marker.get('schema') != item['schema'] or marker.get('table') != item['table'] or marker.get('limit') != 0:
                raise ValueError('Table identity/scope mismatch')
            expected_rows = item.get('metadata_row_count')
            return {'table': key, **value, 'metadata_expected_rows': int(expected_rows) if expected_rows else None}
        except (ValueError, OSError, KeyError, EOFError) as exc:
            return {'table': key, 'error': str(exc)}

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for number, value in enumerate(pool.map(one, expected), 1):
            (errors if 'error' in value else verified).append(value)
            if number % 100 == 0:
                print(json.dumps({'checked_tables': number, 'errors': len(errors)}), flush=True)
    report = {'complete': not errors and len(verified) == len(expected),
              'checked_at': datetime.now(timezone.utc).isoformat(),
              'validation': 'all_file_sha256_and_all_chunk_manifest_counts_and_three_decoded_rows_per_chunk',
              'source_database_contacted': False, 'expected_tables': len(expected),
              'verified_tables': len(verified), 'rows': sum(v['rows'] for v in verified),
              'chunks': sum(v['chunks'] for v in verified),
              'compressed_bytes': sum(v['compressed_bytes'] for v in verified),
              'metadata_row_count_differences': [v for v in verified if v['metadata_expected_rows'] is not None and v['rows'] != v['metadata_expected_rows']],
              'errors': errors}
    (root / 'verification-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    cache_path.write_text(json.dumps(cache))
    print(json.dumps(report, ensure_ascii=False))
    if not report['complete']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
