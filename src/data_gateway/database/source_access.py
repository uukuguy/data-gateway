"""Compatibility alias for the database provider implementation."""
import sys
from grid_database.database import source_access as _implementation
sys.modules[__name__] = _implementation
