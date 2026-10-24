#!/usr/bin/env python3
"""Build a metadata-only or full SQLite snapshot from a verified local export."""
import argparse
import json
from pathlib import Path
from data_gateway.snapshot_builder import build_snapshot

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--export', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--metadata-only', action='store_true')
    parser.add_argument('--reserve-gib', type=float, default=5)
    args = parser.parse_args()
    if args.reserve_gib < 0:
        parser.error('reserve-gib must be nonnegative')
    print(json.dumps(build_snapshot(args.export, args.output,
                                   groups={'full_metadata'} if args.metadata_only else None,
                                   reserve_bytes=int(args.reserve_gib * 1024**3)), ensure_ascii=False))
