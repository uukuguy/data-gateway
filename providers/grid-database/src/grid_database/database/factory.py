"""Instantiate an engine driver; callers always use DatabaseBackend."""
from pathlib import Path
from grid_database.database.backend import DatabaseBackend
from grid_database.database.drivers import DamengDriver, SQLiteDriver


def create_backend(config, root):
    root = Path(root)
    def path(value):
        return (root / value).resolve() if value else None
    if config.driver == 'sqlite':
        driver = SQLiteDriver(data_path=path(config.data_path), metadata_path=path(config.metadata_path), timeout=config.timeout_seconds)
    else:
        driver = DamengDriver(path(config.credentials_file), jdbc_jar=path(config.jdbc_jar), timeout=config.timeout_seconds)
    return DatabaseBackend(driver, source_id=config.source_id, schemas=config.schemas,
                           snapshot_id=config.snapshot_id, max_rows=config.max_rows,
                           origin=getattr(config, 'origin', 'source'))
