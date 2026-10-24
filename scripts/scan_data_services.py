#!/usr/bin/env python3
"""Scan configured upstream services and MCP independently; export alignment facts."""
from data_gateway.service_scan import main

if __name__ == '__main__':
    raise SystemExit(main())
