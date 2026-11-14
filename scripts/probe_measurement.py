#!/usr/bin/env python3
"""Read-only probe through the gateway; never substitutes synthetic data."""
import argparse
import json
from pathlib import Path
import time

from data_gateway.service import Gateway


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True, help='Explicit source profile required; test source uses config/gateway.epri-test.json')
    parser.add_argument('--data-ref', default='epri.sample')
    parser.add_argument('--start', default='2021-01-05T00:00:00+08:00')
    parser.add_argument('--end', default='2021-01-05T01:15:00+08:00')
    parser.add_argument('--timeout', type=float, default=5)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if not 0 < args.timeout <= 120:
        parser.error('timeout must be in (0, 120] seconds')
    gateway = Gateway.from_file(args.config)
    gateway.catalog.settings.measurement.timeout_seconds = args.timeout
    gateway.limits.max_query_seconds = args.timeout
    began = time.monotonic()
    result = gateway.get_operation_series(args.data_ref, args.start, args.end)
    result['provenance']['probe_elapsed_seconds'] = round(time.monotonic() - began, 3)
    encoded = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded, encoding='utf-8')
    print(encoded, end='')
    return 0 if result['status'] in {'ok', 'partial'} else 1


if __name__ == '__main__':
    raise SystemExit(main())
