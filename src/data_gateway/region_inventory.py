"""Compatibility alias for database provider domain services."""
import sys
from grid_database.domain import region_inventory as _implementation
sys.modules[__name__] = _implementation
