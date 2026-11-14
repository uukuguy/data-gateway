"""Atomically publish scanned provider facts; gateways reload them on discovery/calls."""
from datetime import datetime, timezone
import json
from pathlib import Path
import os
import tempfile

from .measurement import SourceError


def manifest_path(config, root):
    return (Path(root)/config.discovery_manifest).resolve() if config.discovery_manifest else None


def provider_identity(config):
    return {'host':config.host, 'port':config.port, 'group':config.group}


def read_manifest(config, root):
    path=manifest_path(config,root)
    if path is None:raise ValueError('No discovery manifest configured')
    if not path.exists():return {}
    try:
        if path.stat().st_size>1024*1024:raise ValueError('Discovery manifest exceeds 1 MiB')
        document=json.loads(path.read_text())
        if document.get('provider')!=provider_identity(config):
            raise SourceError('discovery_provider_mismatch','Discovery manifest belongs to another provider; rerun configured scan')
        if document.get('schema_version')!=1:raise ValueError('Unsupported discovery manifest schema')
        services=document['services']
        validate_services(services)
        return services
    except (OSError,ValueError,KeyError,TypeError,AttributeError) as error:
        raise SourceError('discovery_manifest_invalid',str(error)) from error


def validate_services(services):
    if not isinstance(services,dict):raise ValueError('Discovery services must be an object')
    for service,methods in services.items():
        if not isinstance(service,str) or not isinstance(methods,dict):raise ValueError('Invalid service entry')
        if any(not isinstance(k,str) or not isinstance(v,str) for k,v in methods.items()):
            raise ValueError('Invalid method or request DTO')


def synchronize_manifest(config, root, services):
    """Publish observed metadata only; never generate adapters or mutate source data."""
    path=manifest_path(config,root)
    if path is None:return {'status':'not_required','mode':'live_provider'}
    validate_services(services)
    if not services or not any(services.values()):raise ValueError('Empty provider observation cannot replace discovery manifest')
    document={'schema_version':1, 'updated_at':datetime.now(timezone.utc).isoformat(),
              'provider':provider_identity(config), 'services':services,
              'scope':'scanned_provider_methods_not_business_data_availability'}
    body=json.dumps(document,ensure_ascii=False,indent=2)+'\n'
    if len(body.encode())>1024*1024:raise ValueError('Discovery manifest exceeds 1 MiB')
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,
                prefix=path.name+'.',suffix='.tmp',delete=False) as handle:
            temporary=Path(handle.name);handle.write(body);handle.flush();os.fsync(handle.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)
    return {'status':'synchronized','mode':'scanned_manifest','path':str(path),
            'service_count':len(services),'method_count':sum(len(m) for m in services.values())}
