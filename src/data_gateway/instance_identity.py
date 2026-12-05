"""Persistent deployment identity, independent of endpoint and source configuration."""
import json
import os
import re
import sys
from pathlib import Path
import tempfile
from uuid import UUID, uuid4



def installed_source_sha256():
    """Read the manifest paired with the non-editable release environment."""
    prefix = Path(sys.prefix).resolve()
    if not Path(__file__).resolve().is_relative_to(prefix):
        return None
    try:
        manifest = json.loads((prefix.parent / 'release.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    source = manifest.get('source_sha256') if isinstance(manifest, dict) else None
    return source if isinstance(source, str) and re.fullmatch(r'[0-9a-f]{64}', source) else None

def deployment_environment():
    labels = {'local_development':'本机研发', 'local_integration':'本机联调',
              'remote_integration':'内网联调', 'offline_install':'离线验证',
              'synthetic_validation':'合成验证', 'sanqu_development':'三区研发',
              'sanqu_trial':'三区试用'}
    environment = os.getenv('DATA_GATEWAY_ENVIRONMENT', '')
    if os.getenv('DATA_GATEWAY_OFFLINE') == '1':
        environment = 'synthetic_validation'
    label = labels.get(environment, '环境未标明')
    return {'id': environment if environment in labels else 'unknown', 'label': label}


def data_source_label(settings, runtime=None):
    """Label published to Capstone. Absence of this field drops the whole instance identity."""
    if runtime is not None:
        names = set()
        for group in runtime.catalog()['toolsets']:
            if set(group.get('published_tools', ())) & set(runtime.published):
                names.add(group.get('provider') or group.get('metadata', {}).get('provider_id') or '来源未声明')
        label = '、'.join(sorted(names)) if names else '未发布业务数据提供方'
        return {'label': label if len(label)<=256 else f'已发布{len(names)}个数据提供方，来源详见提供方声明'}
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


def published_data_environment(runtime):
    environments = set()
    unknown = False
    for name in runtime.published:
        tool = runtime.tools[name]
        environment = (getattr(tool,'provider_metadata',None) or {}).get('data_environment') or getattr(tool.definition.execution,'environment_id',None)
        if environment:
            environments.add(environment)
        else:
            unknown = True
    if not runtime.published:
        return None
    return next(iter(environments)) if len(environments)==1 and not unknown else 'provider_scoped'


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
