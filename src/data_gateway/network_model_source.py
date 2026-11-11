"""Compatibility alias; database implementation belongs to its provider."""
import sys
from grid_database.domain import network_model_source as _implementation
sys.modules[__name__] = _implementation
