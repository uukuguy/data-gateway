#!/usr/bin/env python3
"""Launch synthetic MCP and optional workbench in isolated, freshly generated state."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time

from build_agent_fixture import build
from service_credentials import management_credential


def deny_external_connections(allowed_port=None):
    def audit(event, args):
        if event in {'socket.sendto', 'socket.sendmsg'}:
            # asyncio uses vectored writes when a TCP response is buffered.
            # These are responses on an existing connection, not UDP sends.
            if event == 'socket.sendmsg' and args[1] is None:
                stream = args[0]
                try:
                    if stream.type == socket.SOCK_STREAM and ipaddress.ip_address(stream.getpeername()[0]).is_loopback:
                        return
                except (OSError, ValueError, IndexError):
                    pass
            raise PermissionError('Offline mode rejects datagram sending')
        if event not in {'socket.connect', 'socket.getaddrinfo'}:
            return
        address = args[1] if event == 'socket.connect' else args[:2]
        if not isinstance(address, tuple):
            raise PermissionError('Offline mode rejects non-IP connections')
        try:
            allowed = ipaddress.ip_address(address[0]).is_loopback
        except ValueError:
            allowed = False
        if not allowed or (event == 'socket.connect' and address[1] != allowed_port):
            raise PermissionError('Offline mode rejects this network destination')
    sys.addaudithook(audit)


def validate_fixture(root):
    """Trust deterministic generation, never a caller's provenance assertion."""
    with tempfile.TemporaryDirectory(prefix='synthetic-reference-') as directory:
        reference = Path(directory)
        build(reference)
        expected = {path.name for path in reference.iterdir()}
        if root.is_symlink() or {path.name for path in root.iterdir()} != expected:
            raise ValueError('Unexpected synthetic fixture contents')
        for name in expected:
            path = root / name
            if path.is_symlink() or not path.is_file() or path.stat().st_size != (reference / name).stat().st_size:
                raise ValueError('Invalid synthetic fixture file')
            if path.read_bytes() != (reference / name).read_bytes():
                raise ValueError('Fixture differs from deterministic synthetic generation')


def prepare_fixture(args, fixture_root):
    """Leave a saved research database unchanged. Other fixture modes still check generation."""
    if args.fixture == 'research':
        return
    if args.fixture == 'database':
        from build_database_fixture import validate
        validate(fixture_root)
        return
    if args.fixture == 'model':
        from build_model_fixture import validate
        if (fixture_root / '.cache').exists():
            raise ValueError('Offline startup refuses pre-existing model cache')
        validate(fixture_root)
        return
    validate_fixture(fixture_root)


def prepare_synthetic_binding(root, fixture_root, *, state_dir=None):
    from grid_database.binding import BindingStore, SYNTHETIC_CONFIG
    from data_gateway.atomic_files import atomic_write_json
    config = json.loads((fixture_root / 'gateway.json').read_text())
    binding = dict(config['database'])
    if binding.get('driver') != 'sqlite':
        raise ValueError('Offline fixtures require SQLite')
    binding['origin'] = 'synthetic'
    binding.setdefault('metadata_path', binding['data_path'])
    for key in ('data_path', 'metadata_path'):
        path = (fixture_root / binding[key]).resolve()
        if not path.is_relative_to(fixture_root.resolve()) or not path.is_file():
            raise ValueError('Invalid synthetic fixture database')
        binding[key] = str(path)
    target = root / SYNTHETIC_CONFIG
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic_write_json(target, {'database': binding}, mode=0o600)
    store = BindingStore(state_dir or root, root)
    store.prepare(defaults={'name': 'synthetic'})
    if store.capture()['name'] != 'synthetic':
        raise ValueError('Offline state must use a synthetic binding')


def serve_child(args, root):
    fixture_root = root / 'fixture'
    prepare_fixture(args, fixture_root)
    if args.child != 'workbench' and args.fixture in {'database', 'model', 'research'}:
        prepare_synthetic_binding(root, fixture_root)
    preserved = {key: value for key, value in os.environ.items() if key in {'PATH', 'HOME', 'LANG', 'TMPDIR', 'VIRTUAL_ENV', 'PYTHONPATH', 'DATA_GATEWAY_TOKEN', 'DATA_GATEWAY_MANAGEMENT_TOKEN', 'DATA_GATEWAY_INSTANCE_ID', 'DATA_GATEWAY_IDENTITY_PATH', 'DATA_GATEWAY_OFFLINE_RESUME'}}
    os.environ.clear()
    os.environ.update(preserved)
    os.environ.update(DATA_GATEWAY_STATE_DIR=str(root), DATA_GATEWAY_DIAGNOSTICS_PATH=str(root / 'diagnostics.json'), DATA_GATEWAY_ENVIRONMENT=args.environment, DATA_GATEWAY_OFFLINE='1')
    deny_external_connections(args.port if args.child == 'workbench' else None)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
    if args.child == 'workbench':
        if os.environ.get('DATA_GATEWAY_OFFLINE_RESUME') != '1' and any((root / name).exists() for name in ('runs', 'presets')):
            raise ValueError('Offline workbench refuses pre-existing history or presets')
        import uvicorn
        from starlette.responses import JSONResponse
        from data_gateway.task_ui import create_task_app
        app = create_task_app(fixture_root / 'gateway.json', f'http://127.0.0.1:{args.port}/mcp', root / 'runs', root / 'presets')
        from starlette.middleware.base import BaseHTTPMiddleware
        async def offline_analysis(request, call_next):
            if request.method == 'POST' and request.url.path == '/api/runs':
                return JSONResponse({'error': 'Model analysis disabled in synthetic offline mode'}, status_code=403)
            return await call_next(request)
        app.add_middleware(BaseHTTPMiddleware, dispatch=offline_analysis)
        for route in app.routes:
            if route.path == '/api/config':
                original = route.endpoint
                async def synthetic_config(request):
                    response = await original(request)
                    payload = json.loads(response.body)
                    payload.update(origin='synthetic', offline=True, configured=False, model_analysis_enabled=False)
                    return JSONResponse(payload)
                from starlette.routing import request_response
                route.app = request_response(synthetic_config)
        uvicorn.run(app, host='127.0.0.1', port=args.workbench_port)
    else:
        import uvicorn
        from data_gateway.server import create_server, BearerMiddleware
        from data_gateway.service import Gateway
        from data_gateway.catalog import Catalog
        catalog = Catalog.from_file(fixture_root / 'gateway.json')
        if args.fixture in {'model','research'}:
            catalog.settings.network_models.cache_path = str(root / '.cache' / 'models')
        gateway = Gateway(catalog)
        if args.fixture in {'database', 'model', 'research'}:
            from data_gateway.cache import ResultCache
            gateway.cache = ResultCache(root / '.cache' / 'statistics.sqlite3')
            gateway.limits.cache_path = str(root / '.cache' / 'statistics.sqlite3')
        if args.delay_ms:
            for name in ('get_operation_series', 'get_operation_statistics'):
                original = getattr(gateway, name)
                def delayed(*positional, _original=original, **keywords):
                    time.sleep(args.delay_ms / 1000)
                    return _original(*positional, **keywords)
                setattr(gateway, name, delayed)
        if args.fixture == 'research':
            from synthetic_mcp import configure
            configure(gateway,fixture_root)
        mcp = create_server(gateway, '127.0.0.1', args.port)
        if args.fixture == 'research':
            from synthetic_mcp import register
            register(mcp,gateway,fixture_root)
        if args.transport == 'stdio':
            mcp.run(transport='stdio')
        else:
            app = mcp.streamable_http_app()
            token = os.getenv('DATA_GATEWAY_TOKEN')
            uvicorn.run(BearerMiddleware(app, token, os.getenv('DATA_GATEWAY_MANAGEMENT_TOKEN')) if token else app, host='127.0.0.1', port=args.port)


def supervise_existing(args, root):
    """Restart gateway and workbench against an existing synthetic state without regenerating it."""
    if not args.workbench_port:
        raise ValueError('Resuming a saved state requires the workbench port')
    connection = json.loads((root / 'connection.json').read_text())
    token = connection['headers']['Authorization'].split(' ', 1)[1]
    env = {k: v for k, v in os.environ.items() if not any(x in k.upper() for x in ('API_KEY', 'LLM', 'PROXY'))}
    env['DATA_GATEWAY_OFFLINE_CHILD'] = 'generated-by-offline-supervisor'
    env['DATA_GATEWAY_OFFLINE_RESUME'] = '1'
    env['PYTHONPATH'] = os.pathsep.join(path for path in sys.path if path)
    env['DATA_GATEWAY_TOKEN'] = token
    env['DATA_GATEWAY_MANAGEMENT_TOKEN'] = management_credential(root, token)
    env['DATA_GATEWAY_ENVIRONMENT'] = 'offline_install'
    children = []
    def stop(*unused):
        raise KeyboardInterrupt
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, stop)
    try:
        for role in ('gateway', 'workbench'):
            command = [sys.executable, str(Path(__file__).resolve()), '--child', role, '--state', str(root),
                       '--transport', 'streamable-http', '--port', str(args.port), '--workbench-port', str(args.workbench_port),
                       '--environment', args.environment, '--fixture', args.fixture, '--delay-ms', str(args.delay_ms)]
            with (root / (role + '.log')).open('a') as log:
                children.append(subprocess.Popen(command, env=env, stdout=log, stderr=log))
        print(json.dumps({'origin': 'synthetic', 'resumed': True, 'state': str(root), 'gateway_port': args.port, 'workbench_port': args.workbench_port}), flush=True)
        while all(child.poll() is None for child in children):
            time.sleep(.2)
        raise RuntimeError('Offline child exited; inspect synthetic state logs')
    except KeyboardInterrupt:
        pass
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def run(args, root):
    if args.fixture == 'research':
        from build_synthetic_suite import build as build_suite
        build_suite(root / 'fixture',profile=args.research_profile,seed=args.seed)
    elif args.fixture == 'database':
        from build_database_fixture import build as build_database
        build_database(root / 'fixture', objects=args.objects, days=args.days, seed=args.seed, profile=args.profile)
    elif args.fixture == 'model':
        from build_model_fixture import build as build_model
        build_model(root / 'fixture', stations=args.stations, case=args.case, scenario=args.scenario)
    else:
        build(root / 'fixture')
    if args.port == args.workbench_port:
        raise ValueError('Gateway and workbench ports must differ')
    token = os.environ.get('DATA_GATEWAY_TOKEN') or secrets.token_urlsafe(32)
    connection = root / 'connection.json'
    connection.write_text(json.dumps({'transport':'streamable-http','url': f'http://127.0.0.1:{args.port}/mcp', 'headers': {'Authorization': 'Bearer ' + token}}))
    connection.chmod(0o600)
    os.environ['DATA_GATEWAY_TOKEN'] = token
    os.environ['DATA_GATEWAY_MANAGEMENT_TOKEN'] = management_credential(root, token)
    if not args.workbench_port:
        serve_child(args, root)
        return
    env = {k: v for k, v in os.environ.items() if not any(x in k.upper() for x in ('API_KEY', 'LLM', 'PROXY'))}
    env['DATA_GATEWAY_OFFLINE_CHILD'] = 'generated-by-offline-supervisor'
    env['DATA_GATEWAY_TOKEN'] = token
    env['DATA_GATEWAY_MANAGEMENT_TOKEN'] = management_credential(root, token)
    env['DATA_GATEWAY_ENVIRONMENT'] = 'offline_install'
    children = []
    def stop(*unused):
        raise KeyboardInterrupt
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, stop)
    try:
        for role in ('gateway', 'workbench'):
            command = [sys.executable, str(Path(__file__).resolve()), '--child', role, '--state', str(root),
                       '--transport', 'streamable-http', '--port', str(args.port), '--workbench-port', str(args.workbench_port), '--environment', args.environment, '--fixture', args.fixture, '--delay-ms', str(args.delay_ms)]
            with (root / (role + '.log')).open('w') as log:
                children.append(subprocess.Popen(command, env=env, stdout=log, stderr=log))
        print(json.dumps({'origin': 'synthetic', 'state': str(root), 'gateway_port': args.port, 'workbench_port': args.workbench_port}), flush=True)
        while all(child.poll() is None for child in children):
            time.sleep(.2)
        raise RuntimeError('Offline child exited; inspect synthetic state logs')
    except KeyboardInterrupt:
        pass
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--transport', choices=['stdio', 'streamable-http'], default='stdio')
    parser.add_argument('--port', type=int, default=18005)
    parser.add_argument('--workbench-port', type=int)
    parser.add_argument('--state', type=Path)
    parser.add_argument('--fixture', choices=['series', 'database', 'model', 'research'], default='series')
    parser.add_argument('--research-profile', choices=['quick','research'], default='research')
    parser.add_argument('--objects', type=int)
    parser.add_argument('--days', type=int)
    parser.add_argument('--profile', choices=['small', 'medium', 'large'], default='medium')
    parser.add_argument('--seed', type=int, default=0)
    parser.add_argument('--stations', type=int)
    parser.add_argument('--scenario', default='small_radial')
    parser.add_argument('--case', choices=['topology', 'missing_parameters', 'missing_topology'], default='topology')
    parser.add_argument('--delay-ms', type=int, default=0)
    parser.add_argument('--environment', choices=['local_development', 'local_integration', 'synthetic_validation'], default='synthetic_validation')
    parser.add_argument('--child', choices=['gateway', 'workbench'], help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not 0 <= args.delay_ms <= 30000:
        parser.error('--delay-ms must be between 0 and 30000')
    if args.child:
        if os.environ.pop('DATA_GATEWAY_OFFLINE_CHILD', None) != 'generated-by-offline-supervisor':
            parser.error('Internal child mode requires the offline supervisor')
        if args.state is None:
            parser.error('Child requires generated state')
        serve_child(args, args.state.resolve())
    elif args.state:
        if (args.state / 'connection.json').is_file() and (args.state / 'fixture').is_dir():
            supervise_existing(args, args.state.resolve())
        else:
            args.state.mkdir(mode=0o700, parents=True, exist_ok=False)
            run(args, args.state.resolve())
    else:
        with tempfile.TemporaryDirectory(prefix='data-gateway-synthetic-') as directory:
            run(args, Path(directory))


if __name__ == '__main__':
    main()
