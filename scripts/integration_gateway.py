#!/usr/bin/env python3
"""Validate then switch the local application integration gateway; preserve its token."""
import argparse
import fcntl
import asyncio
import json
import os
from pathlib import Path
import signal
import subprocess
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / 'runtime/integration/service'


def stop(state):
    path = state / 'status.json'
    if not path.exists():
        return
    status = json.loads(path.read_text())
    if status.get('status') != 'running':
        return
    pid = status['supervisor_pid']
    command = subprocess.run(['ps', '-p', str(pid), '-o', 'command='], capture_output=True, text=True).stdout
    if 'scripts/serve_network.py' not in command or str(state) not in command:
        raise RuntimeError('Process ownership mismatch; refusing to stop')
    os.kill(pid, signal.SIGTERM)
    for _ in range(100):
        if json.loads(path.read_text()).get('status') == 'stopped':
            return
        time.sleep(.2)
    raise RuntimeError('Supervisor did not stop')


def start(release, backend, state, port, ui_port):
    state.mkdir(parents=True, exist_ok=True)
    if (state / '.gateway.applied.json').exists():
        raise ValueError('Managed instance: use make config-deploy; legacy start would overwrite operator configuration')
    if (state / ('gateway.' + backend + '.json')).exists():
        raise ValueError('Existing instance configuration must not be regenerated; initialize fixed configuration first')
    config = json.loads((release / ('config/gateway.database.' + backend + '.json')).read_text())
    for key in ('credentials_file', 'data_path', 'metadata_path', 'jdbc_jar'):
        if key in config['database']:
            config['database'][key] = str((release / 'config' / config['database'][key]).resolve())
    config['limits']['cache_path'] = str(state / backend / 'statistics.sqlite3')
    config['network_models']['cache_path'] = str(state / 'models')
    config['network_models']['rules_path'] = str((release / 'config' / config['network_models']['rules_path']).resolve())
    (state / backend).mkdir(exist_ok=True)
    config_path = state / ('gateway.' + backend + '.json')
    config_path.write_text(json.dumps(config, indent=2) + '\n')
    with (state / 'supervisor.log').open('a') as log:
        process = subprocess.Popen([str(release / '.venv/bin/python'), 'scripts/serve_network.py', '--allow-real-source',
            '--config', str(config_path), '--state', str(state),
            '--port', str(port), '--workbench-port', str(ui_port)], cwd=release,
            stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
            env={**os.environ, 'DATA_GATEWAY_RELEASE': release.name if (release / 'release.json').exists() else '', 'DATA_GATEWAY_ENVIRONMENT': 'local_development' if port == 18003 else 'local_integration'})
    for _ in range(200):
        if process.poll() is not None:
            raise RuntimeError('Startup failed; inspect ' + str(state / 'supervisor.log'))
        path = state / 'status.json'
        if path.exists():
            status = json.loads(path.read_text())
            if status.get('status') == 'running' and status.get('supervisor_pid') == process.pid:
                return
        time.sleep(.2)
    process.terminate()
    process.wait(timeout=30)
    raise RuntimeError('Startup timed out')


async def verify(state):
    connection = json.loads((state / 'connection.json').read_text())
    async with httpx.AsyncClient(headers=connection['headers'], trust_env=False, timeout=45) as http:
        async with streamable_http_client(connection['url'], http_client=http) as (reader, writer, _):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                names = {tool.name for tool in (await session.list_tools()).tools}
                assert 'discover_network_models' in names
                result = await session.call_tool('discover_network_models', {})
                assert not result.isError and result.structuredContent['data']['count'] == 10
                result = await session.call_tool('query_source_records',
                    {'table': 'SG_DATACENTER.SG_ORG_DCC_B', 'columns': ['ID', 'NAME'], 'limit': 1})
                if result.isError or not result.structuredContent.get('data', {}).get('rows'):
                    raise RuntimeError('Real database query failed')
                return {'tools': len(names), 'model_scopes': 10, 'database_query': result.structuredContent}


def main():
    global STATE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--release', type=Path, default=ROOT)
    parser.add_argument('--environment', choices=['integration', 'development'], default='integration')
    parser.add_argument('--backend', choices=['dameng', 'sqlite'], required=True)
    parser.add_argument('--allow-real-source', action='store_true', help='Internal confidential environment only')
    args = parser.parse_args()
    if not args.allow_real_source:
        parser.error('Legacy source switching requires --allow-real-source; use scripts/serve_offline.py for synthetic development')
    if args.environment == 'development':
        STATE = ROOT / 'runtime/development-gateway'
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / 'switch.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if (STATE / '.gateway.applied.json').exists():
            parser.error('Managed instance: use make config-deploy RELEASE=/path/to/release')
        if any(STATE.glob('gateway.*.json')):
            parser.error('Existing configuration found; initialize fixed configuration before switching programs')
        release = args.release.resolve()
        if args.environment == 'integration' and not (release / 'release.json').is_file():
            parser.error('Prepared release required')
        candidate = release / ('runtime/candidate-' + args.backend)
        start(release, args.backend, candidate, *( (18005, 18791) if args.environment == 'integration' else (18006, 18792)))
        try:
            evidence = asyncio.run(verify(candidate))
        finally:
            stop(candidate)
        STATE.mkdir(parents=True, exist_ok=True)
        current_path = STATE / 'current.json'
        previous = json.loads(current_path.read_text()) if current_path.exists() else None
        # First migration keeps the pre-existing application's authentication.
        if args.environment == 'integration' and not (STATE / 'connection.json').exists():
            import shutil
            shutil.copyfile(ROOT / 'runtime/network-gateway/connection.json', STATE / 'connection.json')
            (STATE / 'connection.json').chmod(0o600)
        if previous:
            stop(STATE)
        elif args.environment == 'development':
            status_path = STATE / 'status.json'
            if status_path.exists() and json.loads(status_path.read_text()).get('status') == 'running':
                parser.error('Stop the initial make network-serve process before the first managed switch')
        else:
            # Legacy supervisor has no --state flag; validate its exact PID and cwd separately.
            legacy = ROOT / 'runtime/network-gateway/status.json'
            status = json.loads(legacy.read_text())
            if status.get('status') == 'running':
                pid = status['supervisor_pid']
                command = subprocess.check_output(['ps', '-p', str(pid), '-o', 'command='], text=True)
                if 'scripts/serve_network.py' not in command:
                    raise RuntimeError('Legacy process ownership mismatch')
                os.kill(pid, signal.SIGTERM)
                for _ in range(100):
                    if json.loads(legacy.read_text()).get('status') == 'stopped':
                        break
                    time.sleep(.2)
                else:
                    raise RuntimeError('Legacy supervisor did not stop')
                previous = {'release': str(ROOT), 'backend': 'sqlite'}
        port, ui_port = (18001, 18787) if args.environment == 'integration' else (18003, 18789)
        try:
            start(release, args.backend, STATE, port, ui_port)
            asyncio.run(verify(STATE))
        except BaseException:
            stop(STATE)
            if previous:
                start(Path(previous['release']), previous['backend'], STATE, port, ui_port)
            raise
        current = {'release': str(release), 'backend': args.backend, 'previous': previous,
                   'verified_at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'tools': evidence['tools']}
        current_path.write_text(json.dumps(current, indent=2) + '\n')
        (STATE / 'validation.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps({key: current[key] for key in ('release', 'backend', 'tools')}))

if __name__ == '__main__':
    main()
