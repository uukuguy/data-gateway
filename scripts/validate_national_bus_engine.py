#!/usr/bin/env python3
"""Reproducible synthetic multi-year execution; never contacts a production source."""
import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'providers/epri-national-dispatch-bus/src'))
from epri_national_dispatch_bus.execution import Page, Point, QueryEngine
from epri_national_dispatch_bus.planning import aware, plan_query


def validate(root, step_seconds):
    start = datetime(2020, 1, 1, tzinfo=timezone.utc)
    end = datetime(2023, 1, 1, tzinfo=timezone.utc)
    plan = plan_query('synthetic-national-engine-v1', start.isoformat(), end.isoformat(),
                      31 * 86400, 'UTC', {'series': 'generated', 'step_seconds': step_seconds})
    engine = QueryEngine(root)
    job = engine.create(plan)
    calls = 0
    failed_once = False

    def fetch(shard, cursor, timeout_seconds):
        nonlocal calls, failed_once
        calls += 1
        if calls == 5 and not failed_once:
            failed_once = True
            raise TimeoutError('Injected synthetic failure')
        first, last = aware(shard.start), aware(shard.end)
        offset = int(cursor or 0)
        count = int((last - first).total_seconds()) // step_seconds
        stop = min(count, offset + 500)
        points = []
        for index in range(offset, stop):
            stamp = first + timedelta(seconds=index * step_seconds)
            global_index = int((stamp - start).total_seconds()) // step_seconds
            points.append(Point('generated', stamp.isoformat(), str(Decimal(global_index % 97) / 10), 'MW', 'valid'))
        return Page(points, str(stop) if stop < count else None,
                    coverage_verified=True)  # Generated fixture has an explicit complete sampling grid.

    began = time.perf_counter()
    first = engine.advance(job, fetch, source_fingerprint=plan.source_fingerprint,
                           max_calls=5000, max_elapsed_seconds=300)
    if first['state'] != 'failed' or first['point_count'] != 2000:
        raise AssertionError('Injected failure did not retain exactly four successful pages')
    engine = QueryEngine(root)
    final = engine.advance(job, fetch, source_fingerprint=plan.source_fingerprint,
                           retry_failed=True, max_calls=5000, max_elapsed_seconds=300)
    elapsed = time.perf_counter() - began
    expected_count = int((end - start).total_seconds()) // step_seconds
    cycles, remainder = divmod(expected_count, 97)
    expected_sum = Decimal(cycles * (96 * 97 // 2) + remainder * (remainder - 1) // 2) / 10
    if final['state'] != 'succeeded' or final['aggregates'][0]['count'] != expected_count:
        raise AssertionError('Multi-year execution did not finish the requested sample count')
    if Decimal(final['aggregates'][0]['sum']) != expected_sum:
        raise AssertionError('Streaming sum differs from independent closed-form calculation')
    cursor, read_count, previous = None, 0, None
    while True:
        page = engine.read(job, cursor=cursor, limit=1000)
        for point in page['points']:
            stamp = aware(point['time'])
            if previous is not None and stamp - previous != timedelta(seconds=step_seconds):
                raise AssertionError('Result has a duplicate or missing time slot')
            previous = stamp
            read_count += 1
        cursor = page['next_cursor']
        if cursor is None:
            break
    if read_count != expected_count:
        raise AssertionError('Keyset pagination did not return all committed points')
    return {'environment': 'synthetic_only', 'production_source_contacted': False,
            'requested_start': start.isoformat(), 'requested_end_exclusive': end.isoformat(),
            'step_seconds': step_seconds, 'shards': len(plan.shards),
            'expected_points': expected_count, 'actual_points': final['point_count'],
            'independent_expected_sum': str(expected_sum), 'actual_sum': final['aggregates'][0]['sum'],
            'source_calls': final['source_calls'], 'injected_failures': 1,
            'durable_restart_verified': True, 'result_pagination_verified': True,
            'execution_seconds': round(elapsed, 3), 'database_bytes': engine.path.stat().st_size,
            'data_coverage': final['data_coverage'],
            'limits': 'Synthetic source timing does not establish national-bus performance or measurement semantics.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--step-seconds', type=int, choices=[60, 900], default=900)
    parser.add_argument('--output', type=Path, default=ROOT / 'runtime/validation/national-bus-engine/report.json')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='national-bus-engine-') as root:
        report = validate(root, args.step_seconds)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
