"""Pinned SDK environments. PyPSA and pandapower have incompatible pandas requirements."""
from functools import lru_cache
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

BASELINE={'pandapower':'3.4.0','pypsa':'1.3.0'}


def interpreter(target):
    if target=='pandapower':return sys.executable
    value=os.getenv('DATA_GATEWAY_PYPSA_PYTHON')
    return value or str(Path(sys.prefix).parent/'engines/pypsa/.venv/bin/python')


@lru_cache(maxsize=4)
def engine_version(target):
    executable=interpreter(target)
    if not Path(executable).is_file():raise ValueError('Pinned engine environment missing: '+target+'; run make model-engines')
    completed=subprocess.run([executable,'-c','from importlib.metadata import version;print(version('+repr(target)+'))'],
                              capture_output=True,text=True,timeout=30)
    if completed.returncode:raise ValueError('Pinned model SDK unavailable: '+target)
    actual=completed.stdout.strip()
    if actual!=BASELINE[target]:raise ValueError(f'{target} requires {BASELINE[target]}, installed {actual}; use pinned engine environments')
    return actual


def worker_environment():
    # Passing a wheel's entire site-packages shadows the isolated SDK dependencies.
    configured=os.getenv('DATA_GATEWAY_ENGINE_SOURCE_ROOT')
    root=Path(configured).resolve() if configured else Path(__file__).resolve().parent.parent
    if root.name in {'site-packages','dist-packages'} or not (root/'data_gateway/model_engine_worker.py').is_file():
        raise ValueError('Set DATA_GATEWAY_ENGINE_SOURCE_ROOT to an application-only source directory')
    env=dict(os.environ,DATA_GATEWAY_ENGINE_WORKER='1')
    sources = [root]
    # Exporters share database model definitions. Keep application packages
    # together without exposing the host SDK's site-packages to PyPSA.
    for project, package in (('grid-database', 'grid_database'), ('epri-service-bus', 'epri_service_bus')):
        provider = root.parent / 'providers' / project / 'src'
        if (provider / package).is_dir():
            sources.append(provider)
    env['PYTHONPATH']=os.pathsep.join(map(str, sources))
    return env


def worker(action,model=None,target_format='pypsa',directory=None,path=None,calculate=False):
    engine_version(target_format)
    with tempfile.TemporaryDirectory(prefix='gateway-engine-request-') as temp:
        request=Path(temp)/'request.json';response=Path(temp)/'response.json'
        request.write_text(json.dumps({'action':action,'model':model,'target_format':target_format,
            'directory':str(directory) if directory else None,'path':str(path) if path else None,'calculate':calculate},allow_nan=False))
        env=worker_environment()
        completed=subprocess.run([interpreter(target_format),'-m','data_gateway.model_engine_worker',str(request),str(response)],
                                 capture_output=True,text=True,env=env,timeout=600)
        if completed.returncode or not response.exists():
            raise ValueError('Model engine worker failed: '+completed.stderr[-1600:])
        result=json.loads(response.read_text())
        return result


def validate_native(path,target_format,calculate=False):
    return worker('validate',target_format=target_format,path=path,calculate=calculate)
