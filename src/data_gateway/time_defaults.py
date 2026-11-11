"""Compatibility alias; database implementation belongs to its provider."""
import sys
from grid_database.domain import time_defaults as _implementation
sys.modules[__name__] = _implementation
