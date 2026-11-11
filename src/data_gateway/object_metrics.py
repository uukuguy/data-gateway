"""Compatibility alias for database provider domain services."""
import sys
from grid_database.domain import object_metrics as _implementation
sys.modules[__name__] = _implementation
