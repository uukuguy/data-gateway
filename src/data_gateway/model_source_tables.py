"""Compatibility alias; database implementation belongs to its provider."""
import sys
from grid_database.domain import model_source_tables as _implementation
sys.modules[__name__] = _implementation
