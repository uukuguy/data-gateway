"""Local task and manual MCP validation UI; credentials stay on the server."""
import asyncio
from contextlib import asynccontextmanager
import hashlib
import hmac
import io
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import tempfile
from uuid import uuid4
from urllib.parse import urlsplit
import zipfile

from starlette.applications import Starlette
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from starlette.routing import Route
from .agent_runner import run_task
from .task_requirements import resolve_requirements, export_requirements
from .workbench import discover, manual_call, write_json, timestamp


ARTIFACTS = {'report.html', 'report.md', 'run.json', 'document.json', 'task.json',
             'effective-requirements.json', 'request.json', 'response.json', 'review.json'}
EVIDENCE = ARTIFACTS | {'evidence.json', 'events.jsonl', 'mcp-trace.jsonl', 'model-trace.jsonl',
                        'instructions.json', 'discovery.json'}


def public_mcp_url(url, request):
    if not url:
        return None
    configured=os.getenv('DATA_GATEWAY_PUBLIC_URL')
    if configured:
        return configured
    actual=urlsplit(url)
    if actual.hostname in {'gateway','127.0.0.1','localhost','::1'}:
        host=request.url.hostname
        if host and host not in {'127.0.0.1','localhost','::1'}:
            port=os.getenv('DATA_GATEWAY_PUBLIC_PORT') or actual.port or (443 if actual.scheme=='https' else 80)
            return f'{actual.scheme}://{host}:{port}{actual.path}'
    return url


def create_task_app(gateway_config, mcp_url, runs_dir, presets_dir, runner=run_task):
    runs_dir, presets_dir = Path(runs_dir), Path(presets_dir)
    runs_dir.mkdir(parents=True, exist_ok=True)
    presets_dir.mkdir(parents=True, exist_ok=True)
    tasks = {}
    active_manual = set()

    def _is_local_request(request):
        peer = request.client.host if request.client else ''
        if peer == 'testclient':
            return True
        try:
            return ipaddress.ip_address(peer).is_loopback
        except ValueError:
            return False

    def _remote_management_enabled():
        return os.getenv('DATA_GATEWAY_ALLOW_REMOTE_MANAGEMENT') == '1'

    @asynccontextmanager
    async def lifespan(app):
        collector = asyncio.create_task(monitor.collect())
        try:
            yield
        finally:
            collector.cancel()
            await asyncio.gather(collector, return_exceptions=True)
        for task in tasks.values():
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)

    def run_path(identifier):
        if not re.fullmatch('[a-f0-9]{32}', identifier):
            return None
        path = runs_dir/identifier
        return path if path.is_dir() and not path.is_symlink() else None

    def read_state(identifier):
        path = run_path(identifier)
        if path is None:
            return None
        state_file = path/'run.json' if (path/'run.json').is_file() else path/'queue.json'
        if not state_file.is_file():
            return None
        state = json.loads(state_file.read_text())
        state.setdefault('kind', 'model_analysis')
        state['id'] = identifier
        if state.get('status') in {'running', 'queued'} and identifier not in tasks and identifier not in active_manual:
            state.update(status='interrupted', error='服务已重启，此运行未继续执行', finished_at=timestamp())
            write_json(path/'run.json', state)
        if (path/'review.json').is_file():
            state['review'] = json.loads((path/'review.json').read_text())
        return state

    async def toolset_management_page(request):
        from starlette.responses import RedirectResponse
        return RedirectResponse('/', status_code=302)

    async def home(request):
        assets=Path(__file__).parent/'assets'
        from .workbench_layout import apply_page_title, inject_provider_view, version_assets
        html=apply_page_title(version_assets(inject_provider_view((assets/'workbench.html').read_text())))
        return HTMLResponse(html,headers={'Cache-Control':'no-store'})

    # Only read this deployment's explicitly configured local diagnostic store.
    diagnostic_file = os.getenv('DATA_GATEWAY_DIAGNOSTICS_PATH')
    if not diagnostic_file and os.getenv('DATA_GATEWAY_STATE_DIR'):
        diagnostic_file = str(Path(os.environ['DATA_GATEWAY_STATE_DIR'])/'diagnostics/calls.jsonl')

    from .monitor_routes import Monitor
    monitor = Monitor(runs_dir, diagnostic_file, mcp_url)

    async def bus_catalog_page(request):
        from .workbench_layout import render_page
        return HTMLResponse(render_page('bus-catalog.html','服务总线目录','/bus-catalog'),headers={'Cache-Control':'no-store'})

    async def database_catalog_page(request):
        from .workbench_layout import render_page
        return HTMLResponse(render_page('database-catalog.html','数据库目录','/database-catalog'),headers={'Cache-Control':'no-store'})

    # One store per state directory. Active binding is re-read from disk.
    # active() still re-reads active-binding.json. Root follows the gateway file, not this checkout.
    binding_stores = {}

    def binding_store():
        from .server import _binding_repo_root
        from grid_database.binding import BindingStore
        state_dir = Path(os.getenv('DATA_GATEWAY_STATE_DIR', 'runtime'))
        repo_root = _binding_repo_root(Path(gateway_config).parent)
        key = (str(state_dir), str(repo_root))
        store = binding_stores.get(key)
        if store is None:
            store = BindingStore(state_dir, repo_root, dameng_config_path=gateway_config)
            binding_stores[key] = store
        return store

    def default_binding_name():
        from .catalog import Catalog
        settings = Catalog.from_file(gateway_config).settings
        if settings.data_backend != 'database' or settings.database is None:
            return 'sqlite'
        return 'dameng' if settings.database.driver == 'dameng' else 'sqlite'

    def public_binding(record):
        payload = {
            'name': record.get('name'),
            'origin': record.get('result_origin'),
            'source_id': record.get('source_id'),
            'source_nature': record.get('source_nature'),
            'driver': record.get('driver'),
            'source_notes': list(record.get('source_notes') or []),
            'available': bool(record.get('available')),
        }
        reason = record.get('unavailable_reason')
        if reason:
            payload['unavailable_reason'] = reason
        return payload

    async def database_bindings(request):
        from grid_database.binding import BINDING_NAMES, BindingError
        store = binding_store()
        try:
            store.prepare(defaults={'name': default_binding_name()})
        except BindingError as exc:
            return JSONResponse({'reason': exc.reason, 'message': exc.message, 'active': None}, status_code=409)
        if request.method == 'GET':
            return JSONResponse({'active': store.active(), 'bindings': [public_binding(store._record(name)) for name in BINDING_NAMES]})
        if not _is_local_request(request) and not _remote_management_enabled():
            return JSONResponse({'error': '数据库绑定切换默认仅允许本机访问；远程部署需显式启用受保护的管理入口'}, 403)
        try:
            data = await request.json()
        except ValueError:
            raise ValueError('name必须为dameng、sqlite或synthetic') from None
        if not isinstance(data, dict) or data.get('name') not in BINDING_NAMES:
            raise ValueError('name必须为dameng、sqlite或synthetic')
        try:
            return JSONResponse(store.switch(data['name']))
        except BindingError as exc:
            try:
                active = store.active()
            except BindingError:
                active = None
            return JSONResponse({'reason': exc.reason, 'message': exc.message, 'active': active}, status_code=409)

    async def diagnostics_page(request):
        from .workbench_layout import render_page
        return HTMLResponse(render_page('diagnostics.html', '调用任务诊断', '/diagnostics'), headers={'Cache-Control':'no-store'})

    async def diagnostics_data(request):
        from .diagnostics import identifier
        from .diagnostic_reader import read_diagnostics
        if set(request.query_params) - {'task_id','run_id'}:
            return JSONResponse({'error':'只支持任务和运行标识查询'},400)
        task_id, run_id = request.query_params.get('task_id'), request.query_params.get('run_id')
        if any(value is not None and identifier(value) is None for value in (task_id,run_id)) or (run_id and not task_id):
            return JSONResponse({'error':'任务/运行标识无效；运行标识须与任务一起使用'},400)
        if not diagnostic_file:
            return JSONResponse({'status':'not_configured','recent_tasks':[], 'summary':None})
        import anyio
        from functools import partial
        try:
            report = await anyio.to_thread.run_sync(partial(read_diagnostics,diagnostic_file,task_id,run_id))
        except OSError:
            return JSONResponse({'status':'unavailable','error':'本实例诊断日志暂时不可读'},503)
        return JSONResponse(report,headers={'Cache-Control':'no-store'})

    async def analysis(request):
        from .workbench_layout import apply_page_title, version_assets
        return HTMLResponse(apply_page_title(version_assets((Path(__file__).parent/'assets/task-ui.html').read_text())),headers={'Cache-Control':'no-store'})

    async def mark_asset(request):
        return FileResponse(Path(__file__).parent/'assets/mark.svg', media_type='image/svg+xml', headers={'Cache-Control':'no-store'})

    async def tokens_asset(request):
        return FileResponse(Path(__file__).parent/'assets/sgai-tokens.css', media_type='text/css', headers={'Cache-Control':'no-store'})

    async def shell_css_asset(request):
        return FileResponse(Path(__file__).parent/'assets/sgai-shell.css', media_type='text/css', headers={'Cache-Control':'no-store'})

    async def shell_js_asset(request):
        return FileResponse(Path(__file__).parent/'assets/sgai-shell.js', media_type='text/javascript', headers={'Cache-Control':'no-store'})

    async def parameter_asset(request):
        return FileResponse(Path(__file__).parent/'assets/workbench-parameters.js', media_type='text/javascript',headers={'Cache-Control':'no-store'})

    async def toolset_management_asset(request):
        return FileResponse(Path(__file__).parent/'assets/toolset-management.js',headers={'Cache-Control':'no-store'})

    async def contract_asset(request):
        return FileResponse(Path(__file__).parent/'assets/workbench-contracts.js', media_type='text/javascript',headers={'Cache-Control':'no-store'})

    # This describes the workbench process. The target gateway is observed via
    # the MCP initialize response in the existing discovery request.
    from importlib.metadata import version
    from .source_revision import source_revision
    build_info = {'version': version('data-gateway'),
                  'release': os.getenv('DATA_GATEWAY_RELEASE', ''),
                  'scope': 'workbench_process',
                  'source_revision': source_revision()}
    build_info['display'] = 'v' + build_info['version'] + '+' + build_info['source_revision']

    async def config(request):
        from .catalog import Catalog
        settings = Catalog.from_file(gateway_config).settings if not mcp_url else None
        provider = os.getenv('GRID_AGENT_LLM_PROVIDER', 'deepseek')
        key_env = os.getenv('GRID_AGENT_LLM_KEY_ENV', 'DEEPSEEK_API_KEY' if provider == 'deepseek' else 'GRID_AGENT_LLM_API_KEY')
        from .instance_identity import deployment_environment
        return JSONResponse({'build': build_info, 'environment': deployment_environment(), 'offline': os.getenv('DATA_GATEWAY_OFFLINE') == '1', 'model': os.getenv('GRID_AGENT_LLM_MODEL', 'deepseek-flash'),
            'configured': bool(os.getenv(key_env)),
            'gateway': {'transport': 'streamable-http' if mcp_url else 'stdio',
                        'url': public_mcp_url(mcp_url, request),
                        'connection_url': mcp_url,
                        'config': Path(gateway_config).name if not mcp_url else None,
                        'source_mode': settings.measurement.mode if settings else 'remote_mcp',
                        'source_checked': False}, 'manual_testing_available': True})

    async def mcp_discover(request):
        data = await request.json()
        query = data.get('query', '')
        if not isinstance(query, str):
            raise ValueError('query必须为文本')
        refresh = data.get('refresh',False)
        if not isinstance(refresh,bool):
            raise ValueError('refresh必须为布尔值')
        return JSONResponse(await discover(gateway_config, mcp_url, query, refresh=refresh))

    async def mcp_call(request):
        data = await request.json()
        if not isinstance(data.get('tool'), str) or not isinstance(data.get('arguments'), dict):
            raise ValueError('tool必须为工具名称，arguments必须为JSON对象')
        identifier = uuid4().hex
        active_manual.add(identifier)
        try:
            return JSONResponse(await manual_call(gateway_config, mcp_url, runs_dir/identifier, data['tool'], data['arguments']))
        finally:
            active_manual.discard(identifier)

    async def validation_cases(request):
        directory = presets_dir/'mcp-cases'
        directory.mkdir(parents=True, exist_ok=True)
        if request.method == 'GET':
            cases = []
            for path in sorted(directory.glob('*.json')):
                if path.is_symlink():
                    continue
                try:
                    cases.append(json.loads(path.read_text()))
                except (ValueError, OSError):
                    continue
            return JSONResponse({'cases':cases})
        data = await request.json()
        if (not isinstance(data,dict) or set(data) != {'name','tool','arguments'} or
            not isinstance(data['name'],str) or not 1 <= len(data['name'].strip()) <= 80 or
            not isinstance(data['tool'],str) or not re.fullmatch('[a-zA-Z][a-zA-Z0-9_]{0,100}',data['tool']) or
            not isinstance(data['arguments'],dict)):
            raise ValueError('案例需要1至80字名称、工具名称及参数对象')
        if len(json.dumps(data).encode()) > 65536:
            raise ValueError('案例参数不能超过64KB')
        if len(list(directory.glob('*.json'))) >= 200:
            raise ValueError('案例数量已达200，请先整理案例文件')
        entry = {**data,'name':data['name'].strip(),'id':uuid4().hex,'created_at':timestamp()}
        write_json(directory/(entry['id']+'.json'),entry)
        return JSONResponse(entry)

    async def presets(request):
        if request.method == 'GET':
            entries = []
            for path in sorted(presets_dir.glob('*.json')):
                try:
                    entries.append({'name': path.stem, 'requirements': resolve_requirements(json.loads(path.read_text())).model_dump()})
                except (ValueError, OSError):
                    continue
            return JSONResponse({'presets': entries})
        data = await request.json()
        name = data.get('name', '')
        if not re.fullmatch(r'[\w-]{1,60}', name):
            return JSONResponse({'error': '名称仅支持文字、数字、下划线和短横线，最长60字'}, 400)
        value = resolve_requirements(temporary=data.get('requirements', {}))
        path = presets_dir/(name+'.json')
        try:
            with path.open('x', encoding='utf-8') as handle:
                json.dump(value.model_dump(), handle, ensure_ascii=False, indent=2)
        except FileExistsError:
            return JSONResponse({'error': '同名预设已存在，请使用新名称'}, 409)
        return JSONResponse({'name': name})

    async def export(request):
        data = await request.json()
        if data.get('kind') not in {'prompt', 'skill'}:
            return JSONResponse({'error': 'kind must be prompt or skill'}, 400)
        requirements = resolve_requirements(temporary=data.get('requirements', {}))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'draft.md'
            export_requirements(requirements, path, data['kind'])
            return PlainTextResponse(path.read_text(), headers={'Content-Disposition': 'attachment; filename="requirements-draft.md"'})

    async def start(request):
        data = await request.json()
        question = data.get('question', '')
        if not isinstance(question, str) or not question.strip():
            return JSONResponse({'error': '请填写任务问题'}, 400)
        requirements = resolve_requirements(temporary=data.get('requirements', {}))
        identifier = uuid4().hex
        write_json(runs_dir/identifier/'queue.json', {'id': identifier, 'kind': 'model_analysis',
            'question': question, 'status': 'queued', 'started_at': timestamp()})
        async def execute():
            try:
                await runner(question, requirements, gateway_config, runs_dir/identifier,
                    mcp_url=mcp_url, task_metadata={'entry': 'local_web'})
            except asyncio.CancelledError:
                raise
            except Exception:
                logging.getLogger(__name__).exception('Model run failed before completion')
                path = runs_dir/identifier/'run.json'
                state = json.loads(path.read_text()) if path.exists() else json.loads((runs_dir/identifier/'queue.json').read_text())
                state.update(status='failed', error='运行异常结束，请查看服务日志', finished_at=timestamp())
                write_json(path, state)
        tasks[identifier] = asyncio.create_task(execute())
        return JSONResponse({'id': identifier})

    async def status(request):
        identifier = request.path_params['identifier']
        try:
            state = read_state(identifier)
        except json.JSONDecodeError:
            return JSONResponse({'status': 'running'})
        if state is None:
            return JSONResponse({'error': 'Unknown run'}, 404)
        task = tasks.get(identifier)
        if task and task.done() and state.get('status') in {'running','queued'}:
            state.update(status='failed', error='运行异常结束，请检查服务日志')
        return JSONResponse(state)

    async def history(request):
        entries = []
        paths = {p.parent: p for p in runs_dir.glob('*/queue.json')}
        paths.update({p.parent: p for p in runs_dir.glob('*/run.json')})
        for path in sorted(paths.values(), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                state = read_state(path.parent.name)
                if state:
                    entries.append({k: state[k] for k in ('id','kind','status','question','tool','started_at','elapsed_seconds','artifact','review','response_status') if k in state})
            except (ValueError, OSError):
                continue
            if len(entries) >= 100:
                break
        return JSONResponse({'runs': entries})

    async def review(request):
        path = run_path(request.path_params['identifier'])
        if path is None:
            return JSONResponse({'error': 'Unknown run'}, 404)
        data = await request.json()
        if data.get('verdict') not in {'pass', 'fail', 'needs_followup'}:
            raise ValueError('请选择通过、不通过或待核实')
        notes = data.get('notes', '')
        if not isinstance(notes, str) or len(notes) > 10000:
            raise ValueError('验收说明必须为文本且不超过10000字')
        value = {'verdict': data['verdict'], 'notes': notes, 'updated_at': timestamp(), 'kind': 'human_review'}
        write_json(path/'review.json', value)
        return JSONResponse(value)

    async def cancel(request):
        identifier = request.path_params['identifier']
        task = tasks.get(identifier)
        if task is None:
            return JSONResponse({'error': '没有正在执行的本次会话任务'}, 404)
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            path = runs_dir/identifier/'run.json'
            state = json.loads(path.read_text()) if path.exists() else {'id': identifier}
            state.update(status='interrupted', error='用户已停止任务', finished_at=timestamp())
            write_json(path, state)
        return JSONResponse(read_state(identifier) or {'status': 'interrupted'})

    async def artifact(request):
        identifier, name = request.path_params['identifier'], request.path_params['name']
        directory = run_path(identifier)
        if directory is None:
            return PlainTextResponse('Not found', 404)
        if name == 'evidence.zip':
            output = io.BytesIO()
            with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                for item in sorted(directory.iterdir()):
                    if item.is_file() and not item.is_symlink() and item.name in EVIDENCE:
                        archive.write(item, item.name)
            return Response(output.getvalue(), media_type='application/zip', headers={
                'Content-Disposition': 'attachment; filename="evidence-'+identifier+'.zip"'})
        if name not in ARTIFACTS:
            return PlainTextResponse('Not found', 404)
        path = directory/name
        return FileResponse(path) if path.is_file() and not path.is_symlink() else PlainTextResponse('Not found', 404)

    async def aggregate_page(request):
        from .workbench_layout import render_page
        return HTMLResponse(render_page('aggregate-cache.html', '预处理缓存', '/cache'), headers={'Cache-Control': 'no-store'})

    async def mcp_services_page(request):
        from .workbench_layout import render_page
        return HTMLResponse(render_page('mcp-services.html','接入服务管理','/mcp-services'),headers={'Cache-Control':'no-store'})

    async def mcp_services_asset(request):
        return FileResponse(Path(__file__).parent/'assets/mcp-services.js',media_type='text/javascript',headers={'Cache-Control':'no-store'})

    async def manage_mcp_services(request):
        if not mcp_url:return JSONResponse({'error':'需要运行中的HTTP网关'},400)
        payload=await request.json()
        if not isinstance(payload,dict):return JSONResponse({'error':'请求须为JSON对象'},400)
        local = _is_local_request(request)
        if not local and payload.get('action')!='list' and not _remote_management_enabled():
            return JSONResponse({'error':'当前实例未允许远程管理'},403)
        token=os.getenv('DATA_GATEWAY_MANAGEMENT_TOKEN')
        if not token:return JSONResponse({'error':'工作台未配置独立管理凭据'},403)
        import httpx
        endpoint=urlsplit(mcp_url)._replace(path='/admin/mcp-services',query='',fragment='').geturl()
        async with httpx.AsyncClient(trust_env=False,timeout=45) as client:
            response=await client.post(endpoint,json=payload,headers={'Authorization':'Bearer '+token})
        return JSONResponse(response.json(),status_code=response.status_code)

    async def manage_toolsets(request):
        if not mcp_url:
            return JSONResponse({'error':'Registration requires a running HTTP gateway'},400)
        local = _is_local_request(request)
        payload=await request.json()
        origin=request.headers.get('origin')
        if origin and urlsplit(origin).netloc != request.headers.get('host'):
            return JSONResponse({'error':'不允许跨站执行管理操作'},403)
        cache_operation=payload.get('action') in {'aggregate_check','aggregate_rebuild'}
        remote_cache_allowed=cache_operation and os.getenv('DATA_GATEWAY_ALLOW_REMOTE_CACHE_MANAGEMENT')=='1'
        refresh_fields={'refresh_mcp':{'action','connection_id'},'apply_mcp_refresh':{'action','ticket','generation','allow_removals'}}
        allowed_fields=refresh_fields.get(payload.get('action'))
        remote_refresh_allowed=(os.getenv('DATA_GATEWAY_ALLOW_REMOTE_MCP_REFRESH')=='1'
            and allowed_fields is not None and set(payload)<=allowed_fields
            and bool(payload.get('connection_id') if payload.get('action')=='refresh_mcp' else payload.get('ticket')))
        # The workbench page is the management UI, and a published port is not a loopback peer.
        # Set DATA_GATEWAY_ALLOW_REMOTE_MANAGEMENT=1 to explicitly allow remote management mutations.
        if not local and not remote_cache_allowed and not remote_refresh_allowed and payload.get('action') not in {'catalog', 'aggregate_status'} and not _remote_management_enabled():
            return JSONResponse({'error':'工具集管理默认仅允许本机访问；远程部署需配置受信管理入口'},403)
        management_token=os.getenv('DATA_GATEWAY_MANAGEMENT_TOKEN')
        if not management_token:
            return JSONResponse({'error':'当前工作台未配置独立管理凭据'},403)
        import httpx
        address=urlsplit(mcp_url)
        endpoint=address._replace(path='/admin/toolsets',query='',fragment='').geturl()
        headers={}
        headers['Authorization']='Bearer '+management_token
        async with httpx.AsyncClient(trust_env=False,timeout=45) as client:
            response=await client.post(endpoint,json=payload,headers=headers)
        return JSONResponse(response.json(),status_code=response.status_code)

    async def workbench_health(request):
        return JSONResponse({'status': 'ok', 'service': 'data-gateway-workbench'})

    app = Starlette(routes=[*monitor.routes, Route('/', home), Route('/health', workbench_health), Route('/cache', aggregate_page), Route('/bus-catalog',bus_catalog_page), Route('/database-catalog', database_catalog_page), Route('/api/database-bindings', database_bindings, methods=['GET', 'POST']), Route('/toolsets', toolset_management_page), Route('/assets/toolset-management.js',toolset_management_asset), Route('/diagnostics', diagnostics_page), Route('/api/diagnostics', diagnostics_data), Route('/assets/mark.svg', mark_asset), Route('/assets/sgai-tokens.css', tokens_asset), Route('/assets/sgai-shell.css', shell_css_asset), Route('/assets/sgai-shell.js', shell_js_asset), Route('/assets/workbench-parameters.js', parameter_asset), Route('/assets/workbench-contracts.js', contract_asset), Route('/analysis', analysis), Route('/api/mcp/cases', validation_cases, methods=['GET','POST']), Route('/api/config', config),
        Route('/api/toolsets/manage', manage_toolsets, methods=['POST']),
        Route('/mcp-services',mcp_services_page), Route('/assets/mcp-services.js',mcp_services_asset),
        Route('/api/mcp-services/manage',manage_mcp_services,methods=['POST']),
        Route('/api/mcp/discover', mcp_discover, methods=['POST']),
        Route('/api/mcp/call', mcp_call, methods=['POST']), Route('/api/runs', history, methods=['GET']),
        Route('/api/runs/{identifier}/review', review, methods=['POST']),
        Route('/api/runs/{identifier}/cancel', cancel, methods=['POST']),
        Route('/api/presets', presets, methods=['GET','POST']), Route('/api/export', export, methods=['POST']),
        Route('/api/runs', start, methods=['POST']), Route('/api/runs/{identifier}', status),
        Route('/runs/{identifier}/{name}', artifact)], lifespan=lifespan)

    async def validate_requests(request, call_next):
        workbench_token = os.getenv('DATA_GATEWAY_WORKBENCH_TOKEN')
        path = request.url.path
        if workbench_token and (path.startswith('/api/') or path.startswith('/runs/')) and path != '/api/config':
            supplied = (request.headers.get('authorization') or '').encode('utf-8')
            expected = ('Bearer ' + workbench_token).encode('utf-8')
            if not hmac.compare_digest(supplied, expected):
                return JSONResponse({'error': 'unauthorized'}, 401)
        if request.method == 'POST':
            origin = request.headers.get('origin')
            if origin and urlsplit(origin).netloc != request.headers.get('host'):
                return JSONResponse({'error': 'Cross-origin writes are disabled'}, 403)
        try:
            response = await call_next(request)
        except (ValueError, TypeError) as exc:
            response = JSONResponse({'error': str(exc)}, 400)
        except Exception as exc:
            logging.getLogger(__name__).exception('Workbench request failed')
            response = JSONResponse({'error': '网关请求失败：'+type(exc).__name__+'；请查看服务日志或运行证据'}, 502)
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('X-Frame-Options', 'DENY')
        response.headers.setdefault('Referrer-Policy', 'no-referrer')
        response.headers.setdefault(
            'Content-Security-Policy',
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'",
        )
        return response
    from starlette.middleware.base import BaseHTTPMiddleware
    app.add_middleware(BaseHTTPMiddleware, dispatch=validate_requests)
    return app
