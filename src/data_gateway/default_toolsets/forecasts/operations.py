"""Compatibility alias for the database provider toolset."""
import sys
from grid_database.toolsets.forecasts import operations as _implementation
sys.modules[__name__] = _implementation
