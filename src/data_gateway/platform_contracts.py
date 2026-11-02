"""Data-independent platform contracts, available without any toolset."""
import json
from pathlib import Path


def concepts():
    return json.loads((Path(__file__).parent / 'assets/platform/concepts.json').read_text())
