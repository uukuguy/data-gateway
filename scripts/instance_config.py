"""Operator-owned instance JSON configuration: offline check and reversible reload.

Only gateway.<backend>.json and launcher.json are editable inputs. Dot-prefixed
applied copies are generated rollback checkpoints, never alternate config sources.
"""
import argparse
import asyncio
from copy import deepcopy
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import time
import sys

ROOT=Path(__file__).resolve().parents[1]


def read(path):return json.loads(Path(path).read_text())
def digest(text):return hashlib.sha256(text.encode()).hexdigest()
def atomic(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+'.tmp');tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n');tmp.chmod(0o600);tmp.replace(path)


def rebase(active,old_settings,new_settings):
    if active['base']!=digest(old_settings):raise ValueError('Applied configuration does not match saved registrations; refusing to replace state')
    candidate=deepcopy(active);candidate['base']=digest(new_settings);return candidate


def launcher_arguments(release,state,launch):
    release,state=Path(release),Path(state)
    for key in ('port','workbench_port'):
        if type(launch.get(key)) is not int or not 1<=launch[key]<=65535:raise ValueError('Invalid launcher '+key)
    if launch['port']==launch['workbench_port']:raise ValueError('Gateway and workbench ports must differ')
    for key in ('host','public_host','environment'):
        if not isinstance(launch.get(key),str) or not launch[key]:raise ValueError('Missing launcher '+key)
    if launch['environment'] not in {'local_development','local_integration','remote_integration','offline_install'}:
        raise ValueError('Invalid launcher environment')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.\-]*',launch['public_host']) or launch['public_host']=='0.0.0.0':
        raise ValueError('Invalid launcher public_host')
    if not isinstance(launch.get('environment_variables',{}),dict):raise ValueError('Invalid launcher environment_variables')
    for key,value in launch.get('environment_variables',{}).items():
        if not isinstance(value,str) or not key or '=' in key or '\x00' in key or '\x00' in value:
            raise ValueError('Invalid launcher environment entry')
        if key in {'DATA_GATEWAY_TOKEN','DATA_GATEWAY_MANAGEMENT_TOKEN','DATA_GATEWAY_STATE_DIR'}:
            raise ValueError('Credentials and state identity must use existing private instance files')
    return [str(release/'.venv/bin/python'),str(release/'scripts/serve_network.py'),'--allow-real-source',
            '--config',str(state/'.gateway.applied.json'),'--state',str(state),'--host',launch['host'],
            '--public-host',launch['public_host'],'--port',str(launch['port']),'--workbench-port',str(launch['workbench_port']),
            '--environment',launch['environment']]


INSPECT = r'''
import hashlib,json,os,shutil,socket,sys,tempfile
from pathlib import Path
from unittest.mock import patch
from data_gateway.contracts import Settings
from data_gateway.catalog import Catalog
from data_gateway.instance_context import InstanceContext
from data_gateway.toolset_management import ToolsetManagement
from data_gateway.toolset_runtime import PLATFORM_NAMES
payload=json.load(sys.stdin)
try:
 settings=Settings.model_validate(payload['config']);normalized=settings.model_dump_json()
 result={'normalized':normalized}
 if payload.get('active') is not None:
  with tempfile.TemporaryDirectory(prefix='gateway-config-check-') as folder:
   state=Path(folder);(state/'toolset-management').mkdir()
   active=payload['active'];active['base']=hashlib.sha256(normalized.encode()).hexdigest()
   (state/'toolset-management/active.json').write_text(json.dumps(active))
   secrets=Path(payload['state'])/'connection-secrets.json'
   if secrets.exists():shutil.copy2(secrets,state/'connection-secrets.json')
   os.environ['DATA_GATEWAY_STATE_DIR']=str(state);os.environ['DATA_GATEWAY_AGGREGATE_AUTOSTART']='0'
   with patch.object(socket.socket,'connect',side_effect=AssertionError('Network access is forbidden during configuration check')):
    manager=ToolsetManagement(InstanceContext(Catalog(settings,payload['root'])),state)
    names=manager.runtime.published|PLATFORM_NAMES
    if payload.get('derived_preview'):
     from data_gateway.derived_trial import SLICE_TOOL_NAMES
     names=names|SLICE_TOOL_NAMES
    if payload.get('dictionary_path'):
     from mcp.server.fastmcp import FastMCP
     from data_gateway.dictionary_tools import register_dictionary_tools
     dictionary=FastMCP('config-check')
     register_dictionary_tools(dictionary, index=Path(payload['dictionary_path']),
         annotations=None, platform_response=None, get_visible_runtime=None,
         dameng_provider=payload.get('dictionary_dameng_provider'))
     import asyncio
     names=names|{tool.name for tool in asyncio.run(dictionary.list_tools())}
    result['published_tools']=sorted(names)
    result['toolsets']=len(manager.runtime.groups)
    result['bus_configured']=settings.measurement.mode!='disabled' or bool(settings.service_bus_models) or bool(settings.service_bus_measurements)
 print(json.dumps(result))
except Exception as error:
 # Never echo config input values, which may contain secret references or secrets.
 details=[{'field':'.'.join(map(str,item['loc'])),'type':item['type']} for item in error.errors()] if hasattr(error,'errors') else []
 print(json.dumps({'error':type(error).__name__,'fields':details}));sys.exit(2)
'''


def inspect_config(release,config,state,active=None,*,derived_preview=False,dictionary_path=None,
                   dictionary_dameng_provider=None):
    payload={'config':config,'root':str(state),'state':str(state),'active':active,'derived_preview':derived_preview,
             'dictionary_path':dictionary_path,'dictionary_dameng_provider':dictionary_dameng_provider}
    env={k:v for k,v in os.environ.items() if not k.startswith('DATA_GATEWAY_') and k!='PYTHONPATH'}
    proc=subprocess.run([str(release/'.venv/bin/python'),'-I','-c',INSPECT],input=json.dumps(payload),text=True,
                        capture_output=True,cwd=release,env=env,timeout=60)
    if proc.returncode:
        try:details=json.loads(proc.stdout)
        except ValueError:details={'error':'Configuration validation failed; no values displayed'}
        raise ValueError(json.dumps(details,ensure_ascii=False))
    return json.loads(proc.stdout)


def start(release,state,launch):
    args=launcher_arguments(release,state,launch)
    env={k:v for k,v in os.environ.items() if not k.startswith('DATA_GATEWAY_') and k!='PYTHONPATH'}
    for key,value in launch.get('environment_variables',{}).items():
        if not isinstance(value,str):raise ValueError('Launcher environment values must be strings')
        if key in {'DATA_GATEWAY_TOKEN','DATA_GATEWAY_MANAGEMENT_TOKEN','DATA_GATEWAY_STATE_DIR'}:raise ValueError('Credentials and state identity must use existing private instance files')
        env[key]=value.replace('{release}',str(release))
    env['DATA_GATEWAY_RELEASE']=release.name
    with (state/'supervisor.log').open('a') as log:
        p=subprocess.Popen(args,cwd=release,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
    for _ in range(200):
        if p.poll() is not None:raise RuntimeError('Instance startup failed; inspect supervisor.log')
        status=read(state/'status.json')
        if status.get('status')=='running' and status.get('supervisor_pid')==p.pid:return status
        time.sleep(.2)
    p.terminate();p.wait(timeout=20);raise RuntimeError('Instance startup timeout')


async def verify(state,expected):
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    connection=read(state/'connection.json')
    async with httpx.AsyncClient(trust_env=False,timeout=30,headers=connection['headers']) as http:
        async with streamable_http_client(connection['url'],http_client=http) as (rd,wr,_):
            async with ClientSession(rd,wr) as session:
                await session.initialize();names={tool.name for tool in (await session.list_tools()).tools}
                if names!=set(expected):raise RuntimeError('Published tool listing differs from checked configuration')
    return len(names)


def paths(state,manifest):
    source=state/('gateway.'+manifest.get('backend','sqlite')+'.json')
    return source,state/'.gateway.applied.json',state/'launcher.json',state/'.launcher.applied.json'


def candidate_integrity(target):
    """Legacy candidates remain explicit; versioned candidates require bound evidence."""
    manifest = read(Path(target) / 'release.json')
    if not isinstance(manifest, dict):
        raise ValueError('Invalid release manifest')
    if 'manifest_version' not in manifest:
        if any(key in manifest for key in ('acceptance', 'files_sha256', 'component_sha256')):
            raise ValueError('Release manifest version missing')
        return {'status': 'legacy_unverified', 'reason': 'release_predates_integrity_manifest'}
    if manifest['manifest_version'] != 1:
        raise ValueError('Unsupported release manifest version')
    from data_gateway.release_manifest import verify_acceptance
    try:
        return verify_acceptance(target)
    except (OSError, KeyError, TypeError) as error:
        raise ValueError('Release manifest inputs or evidence missing') from error


def check(state,target_release=None):
    # A new process cannot recover the old publication under the deployment
    # lock. Do not rebase an uncommitted active.json onto the new configuration.
    if (state/'toolset-management/publication-transaction.json').exists():
        raise ValueError('Pending tool publication; finish or recover it before deployment')
    integrity = candidate_integrity(target_release) if target_release is not None else {'status': 'not_requested'}
    manifest=read(state/'current.json');release=Path(manifest['release_path']);source,applied,launchfile,appliedlaunch=paths(state,manifest)
    if not applied.exists() or not appliedlaunch.exists():raise ValueError('Run config-init before editing instance configuration')
    active=read(state/'toolset-management/active.json');old=inspect_config(release,read(applied),state)
    if digest(old['normalized'])!=active['base']:raise ValueError('Applied checkpoint and registrations differ; no automatic override is allowed')
    target=Path(target_release).resolve() if target_release is not None else release
    if target_release is not None:
        for relative in ('release.json','scripts/serve_network.py','.venv/bin/python'):
            if not (target/relative).is_file():raise ValueError('Prepared release missing required file: '+relative)
    release_info=read(target/'release.json') if target_release is not None else {}
    if not isinstance(release_info,dict):raise ValueError('Invalid prepared release manifest')
    launch=read(launchfile);launcher_arguments(target,state,launch)
    environment=launch.get('environment_variables',{})
    derived_preview=environment.get('DATA_GATEWAY_ENABLE_DERIVED_PREVIEW')=='1'
    dictionary_path=environment.get('DATA_GATEWAY_STANDARD_DICTIONARY')
    if dictionary_path:
        dictionary_path=dictionary_path.replace('{release}',str(target))
        if not (target/Path(dictionary_path)).is_file():
            raise ValueError('Configured dictionary snapshot is missing')
    desired=read(source);new=inspect_config(target,desired,state,active,derived_preview=derived_preview,
        dictionary_path=dictionary_path,
        dictionary_dameng_provider=environment.get('DATA_GATEWAY_DICTIONARY_DAMENG_PROVIDER'))
    new['release_info']=release_info
    new['release_integrity']=integrity
    new['configuration']=desired;new['launcher']=launch
    new.update(source=str(source),applied=str(applied),release_path=str(target),changed=target!=release or desired!=read(applied) or launch!=read(appliedlaunch))
    return manifest,old,new


def reload_config(state,target_release=None):
    from scripts.integration_gateway import stop
    with (state/'switch.lock').open('a') as handle:
        fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        manifest,old,new=check(state,target_release)
        if not new['changed']:return {'status':'unchanged','configuration':new['source'],'live_bus_checked':False}
        release=Path(manifest['release_path']);source,applied,launchfile,appliedlaunch=paths(state,manifest)
        oldconfig,oldlaunch=read(applied),read(appliedlaunch)
        before={name:(state/name).read_bytes() for name in ['instance-id.json','management-token','connection-secrets.json','connection.json','providers/grid-default/active-binding.json'] if (state/name).exists()}
        oldconnection=read(state/'connection.json');original=None;backup=None
        # Stop before taking the publication lock: in-flight admin requests may
        # need that lock to finish gracefully. Recheck their final state below.
        stop(state)
        try:
            with (state/'toolset-management/publish.lock').open('a') as publishing:
                fcntl.flock(publishing,fcntl.LOCK_EX|fcntl.LOCK_NB)
                manifest,old,new=check(state,target_release)
                activefile=state/'toolset-management/active.json';original=read(activefile)
                candidate=rebase(original,old['normalized'],new['normalized'])
                backup=state/'update-backups'/('config-'+str(time.time_ns()));backup.mkdir(mode=0o700,parents=True)
                for path in [source,applied,launchfile,appliedlaunch,activefile,state/'current.json']:
                    shutil.copy2(path,backup/path.name);(backup/path.name).chmod(0o600)
                atomic(applied,new['configuration']);atomic(appliedlaunch,new['launcher']);atomic(activefile,candidate)
                status=start(Path(new['release_path']),state,new['launcher']);count=asyncio.run(verify(state,new['published_tools']))
                if read(activefile)!=candidate:raise RuntimeError('Publication state changed during reload')
                if any(not (state/name).is_file() or (state/name).read_bytes()!=value for name,value in before.items() if name!='connection.json'):raise RuntimeError('Instance identity or credentials changed')
                if read(state/'connection.json')['headers']!=oldconnection['headers']:raise RuntimeError('Reading credential changed')
                # Publish the version under the same lock and rollback boundary.
                next_manifest = deepcopy(manifest)
                if Path(new['release_path'])!=release:
                    release_info=new['release_info']
                    for key in ('release_version','wheel_sha256','installed_from'):
                        next_manifest.pop(key,None)
                        if key in release_info:next_manifest[key]=release_info[key]
                    next_manifest['release']=new['release_path']
                next_manifest.update(previous_release_path=str(release),release_path=new['release_path'],supervisor_pid=status['supervisor_pid'],tools=count,config_source=str(source),applied_config=str(applied),launcher_source=str(launchfile),
                                config_applied_at=time.strftime('%Y-%m-%dT%H:%M:%S%z'),bus_connection_configured=new['bus_configured'],config_backup=str(backup))
                atomic(state/'current.json',next_manifest)
        except BaseException:
            stop(state);atomic(applied,oldconfig);atomic(appliedlaunch,oldlaunch)
            if original is not None:atomic(state/'toolset-management/active.json',original)
            for name, value in before.items():
                path = state/name
                path.parent.mkdir(parents=True, exist_ok=True)
                temporary = path.with_suffix(path.suffix+'.restore.tmp')
                temporary.write_bytes(value)
                temporary.chmod(0o600)
                temporary.replace(path)
            status=start(release,state,oldlaunch);atomic(state/'current.json',dict(manifest,supervisor_pid=status['supervisor_pid']))
            raise
        return {'status':'reloaded','configuration':str(source),'tools':count,'bus_configured':new['bus_configured'],
                'policy_preserved':candidate['policy']==original['policy'],'backup':str(backup),'live_bus_checked':False}


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('action',choices=['init','check','reload']);parser.add_argument('--state',type=Path,default=ROOT/'runtime/integration/service');parser.add_argument('--release',type=Path,help='Validate/apply a prepared program release while preserving instance files');args=parser.parse_args();state=args.state.resolve()
    if args.action=='init':
        if args.release is not None:parser.error('--release applies to check/reload only')
        manifest=read(state/'current.json');source,applied,launchfile,appliedlaunch=paths(state,manifest)
        normalized=inspect_config(Path(manifest['release_path']),read(source),state)['normalized']
        if read(state/'toolset-management/active.json')['base']!=digest(normalized):raise ValueError('Current configuration is not the applied configuration')
        if not launchfile.exists():raise ValueError('Create launcher.json from the documented template first')
        launcher_arguments(Path(manifest['release_path']),state,read(launchfile))
        if applied.exists() or appliedlaunch.exists():raise ValueError('Applied checkpoints already exist; refusing to replace them')
        atomic(applied,read(source));atomic(appliedlaunch,read(launchfile));print(json.dumps({'status':'initialized','configuration':str(source)}))
    elif args.action=='check':
        _,_,new=check(state,args.release);print(json.dumps({k:new[k] for k in ['source','changed','toolsets','bus_configured']}|{'status':'passed','published_tools':len(new['published_tools']),'live_bus_checked':False},ensure_ascii=False))
    else:print(json.dumps(reload_config(state,args.release),ensure_ascii=False))

if __name__=='__main__':
    sys.path.insert(0,str(ROOT))
    main()
