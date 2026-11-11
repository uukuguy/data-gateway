"""Compatibility alias for database provider domain helpers."""
import sys
from grid_database.domain import region_members as _implementation
sys.modules[__name__] = _implementation
