"""Default installation selection, not privileged platform registrations."""
from functools import lru_cache
from pathlib import Path
import json

DIRECTORY=Path(__file__).parent/'assets/toolsets/defaults'


def sources():
    return [str(p.resolve()) for p in sorted(DIRECTORY.glob('*.json'))]


def includes_defaults(selected):
    return 'python:data_gateway.grid_toolsets:load' in selected or any(Path(p).parent.resolve()==DIRECTORY.resolve() for p in selected if not p.startswith('python:'))


@lru_cache(maxsize=1)
def definitions():
    return tuple(json.loads(Path(p).read_text()) for p in sources())
