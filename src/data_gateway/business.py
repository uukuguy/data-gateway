"""Compatibility alias for database provider domain helpers."""
import sys
from grid_database.domain import business as _implementation
sys.modules[__name__] = _implementation
