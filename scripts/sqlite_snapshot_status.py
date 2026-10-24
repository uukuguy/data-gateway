#!/usr/bin/env python3
"""Read local snapshot build status without scanning business records or contacting the source."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sqlite3


def snapshot_status(directory):
    root = Path(directory).resolve()
    if not root.is_dir():
        raise ValueError('Snapshot directory does not exist')
    result = {'directory': str(root), 'source_database_contacted': False,
              'free_bytes': shutil.disk_usage(root).free, 'files': {}}
    for name in ['progress.json', 'job.json', 'job-result.json', 'manifest.json']:
        path = root / name
        if path.exists():
            result[name.removesuffix('.json')] = json.loads(path.read_text())
    pid = result.get('job', {}).get('pid')
    if pid:
        try:
            os.kill(pid, 0)
            result['supervisor_pid_exists'] = True
        except ProcessLookupError:
            result['supervisor_pid_exists'] = False
        except PermissionError:
            result['supervisor_pid_exists'] = True
    rows = chunks = 0
    for role in ['metadata', 'data']:
        path = root / (role + '.sqlite')
        if not path.exists():
            continue
        result['files'][path.name] = {'bytes': path.stat().st_size}
        try:
            with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2) as connection:
                count, total = connection.execute('SELECT COUNT(*),COALESCE(SUM(rows),0) FROM _dg_imports').fetchone()
                rows += total
                chunks += count
                if role == 'metadata':
                    result['remaining_tables'] = [dict(zip(['table', 'expected_rows'], row)) for row in
                        connection.execute("SELECT source_schema || '.' || source_table,row_count FROM _dg_tables WHERE imported=0 ORDER BY row_count")]
                    result['expected_rows'] = connection.execute('SELECT COALESCE(SUM(row_count),0) FROM _dg_tables').fetchone()[0]
        except sqlite3.OperationalError as exc:
            result['files'][path.name]['status_error'] = str(exc)
    result.update(committed_rows=rows, committed_chunks=chunks,
                  note='Counts from committed chunk ledgers; table indexes and final integrity checks can remain after all rows are imported. Separate files are sampled sequentially.')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(snapshot_status(args.output), ensure_ascii=False, indent=2))
