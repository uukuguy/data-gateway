#!/usr/bin/env python3
"""Merge disjoint completed snapshots into a new independent snapshot pair."""
import argparse
import json
from pathlib import Path
from data_gateway.snapshot_extension import extend_snapshot

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base',type=Path,required=True)
    parser.add_argument('--supplement',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(extend_snapshot(args.base,args.supplement,args.output),ensure_ascii=False))
