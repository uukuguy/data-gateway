"""Content revision of the gateway and its bundled provider implementations."""
import hashlib
from pathlib import Path


def source_revision(roots=None):
    if roots is None:
        import data_gateway
        import epri_service_bus
        import epri_national_dispatch_bus
        import grid_database
        roots={module.__name__:Path(module.__file__).parent for module in (data_gateway,epri_service_bus,grid_database,epri_national_dispatch_bus)}
    digest=hashlib.sha256()
    for name,root in sorted(roots.items()):
        for path in sorted(root.rglob('*')):
            if path.is_file() and '__pycache__' not in path.parts and path.suffix not in {'.pyc','.pyo'}:
                digest.update((name+'/'+path.relative_to(root).as_posix()).encode()+b'\0'+path.read_bytes()+b'\0')
    return digest.hexdigest()[:12]
