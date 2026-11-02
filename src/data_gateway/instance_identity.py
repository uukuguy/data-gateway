"""Persistent deployment identity, independent of endpoint and source configuration."""
import json
import os
from pathlib import Path
import tempfile
from uuid import UUID, uuid4


def deployment_environment():
    labels = {'local_development':'本机研发', 'local_integration':'本机联调',
              'remote_integration':'内网联调', 'offline_install':'离线验证',
              'synthetic_validation':'合成验证'}
    environment = os.getenv('DATA_GATEWAY_ENVIRONMENT', '')
    if os.getenv('DATA_GATEWAY_OFFLINE') == '1':
        environment = 'synthetic_validation'
    label = labels.get(environment, '环境未标明')
    return {'id': environment if environment in labels else 'unknown', 'label': label}


def data_source_label(settings):
    """Label published to Capstone. Absence of this field drops the whole instance identity."""
    database = settings.database if settings.data_backend == 'database' else None
    metadata = settings.metadata_database is not None
    bus = settings.data_backend == 'service_bus' and settings.measurement.mode != 'disabled'
    if database is not None:
        names = {'sqlite': 'SQLite', 'dameng': '达梦'}
        label = f'{names.get(database.driver, database.driver)} 数据库后端'
    elif bus and metadata:
        label = '服务总线后端（数据库元数据）'
    elif bus:
        label = '服务总线后端'
    elif metadata:
        label = '数据库元数据后端'
    else:
        label = '本地配置数据'
    synthetic = (database is not None and database.origin == 'synthetic') or (
        bool(settings.datasets) and all(item.origin == 'synthetic' for item in settings.datasets))
    if synthetic:
        label = '合成数据源'
    return {'label': label}


def instance_identity(default_state='runtime/gateway'):
    explicit = os.getenv('DATA_GATEWAY_INSTANCE_ID')
    if explicit:
        identifier = str(UUID(explicit))
    else:
        state = Path(os.getenv('DATA_GATEWAY_STATE_DIR', str(default_state)))
        path = Path(os.getenv('DATA_GATEWAY_IDENTITY_PATH', str(state / 'instance-id.json')))
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            fd, temporary = tempfile.mkstemp(prefix='.instance-', dir=path.parent)
            try:
                with os.fdopen(fd, 'w') as stream:
                    json.dump({'instance_id': str(uuid4())}, stream)
                    stream.write('\n')
                    stream.flush()
                    os.fsync(stream.fileno())
                try:
                    os.link(temporary, path)  # Atomic publication; another starter may win.
                except FileExistsError:
                    pass
            finally:
                Path(temporary).unlink(missing_ok=True)
        if path.is_symlink():
            raise ValueError('Instance identity must be a regular persisted file')
        identifier = str(UUID(json.loads(path.read_text())['instance_id']))
    environment = deployment_environment()
    return {'schema_version': 1, 'instance_id': identifier,
            'instance_name': environment['label'], 'environment': environment,
            'offline': os.getenv('DATA_GATEWAY_OFFLINE') == '1'}
