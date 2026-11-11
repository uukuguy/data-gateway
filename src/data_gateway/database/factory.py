"""Compatibility alias for the database provider implementation."""
import sys
from grid_database.database import factory as _implementation
sys.modules[__name__] = _implementation
