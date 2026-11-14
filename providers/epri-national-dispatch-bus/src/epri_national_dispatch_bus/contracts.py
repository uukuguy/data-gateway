"""Locate bundled registration contracts in an installed wheel or source checkout."""
from pathlib import Path


def contract_directory():
    package = Path(__file__).resolve().parent
    installed = package / 'contracts'
    if installed.is_dir():
        return installed
    # Editable development uses the one canonical provider contract directory.
    if package.parent.name == 'src':
        source = package.parent.parent / 'contracts'
        if source.is_dir():
            return source
    raise RuntimeError('Installed national provider contracts missing')
