"""Local task entry for the validation agent; credentials stay on the server."""
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import re
import tempfile
from uuid import uuid4
from urllib.parse import urlsplit

from starlette.applications import Starlette
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from starlette.routing import Route
from .agent_runner import run_task
from .task_requirements import resolve_requirements, export_requirements


def create_task_app(gateway_config, mcp_url, runs_dir, presets_dir, runner=run_task):
    runs_dir, presets_dir = Path(runs_dir), Path(presets_dir)
    runs_dir.mkdir(parents=True, exist_ok=True)
    presets_dir.mkdir(parents=True, exist_ok=True)
    tasks = {}

    @asynccontextmanager
    async def lifespan(app):
        yield
        for task in tasks.values():
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)

    async def home(request):
        return HTMLResponse((Path(__file__).parent/'assets/task-ui.html').read_text())

    async def config(request):
        return JSONResponse({'model': os.getenv('GRID_AGENT_LLM_MODEL', 'deepseek-flash'),
            'configured': bool(os.getenv(os.getenv('GRID_AGENT_LLM_KEY_ENV', 'DEEPSEEK_API_KEY')))})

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
        tasks[identifier] = asyncio.create_task(runner(question, requirements, gateway_config, runs_dir/identifier,
            mcp_url=mcp_url, task_metadata={'entry': 'local_web'}))
        return JSONResponse({'id': identifier})

    async def status(request):
        identifier = request.path_params['identifier']
        if not re.fullmatch('[a-f0-9]{32}', identifier):
            return JSONResponse({'error': 'Unknown run'}, 404)
        path = runs_dir/identifier/'run.json'
        if path.exists():
            try:
                return JSONResponse(json.loads(path.read_text()))
            except json.JSONDecodeError:
                return JSONResponse({'status': 'running'})
        if identifier in tasks:
            task = tasks[identifier]
            if task.done():
                return JSONResponse({'status': 'failed', 'error': 'Run failed before initialization; inspect server log'})
            return JSONResponse({'status': 'queued'})
        return JSONResponse({'error': 'Unknown run'}, 404)

    async def artifact(request):
        identifier, name = request.path_params['identifier'], request.path_params['name']
        allowed = {'report.html', 'report.md', 'run.json', 'document.json', 'task.json', 'effective-requirements.json'}
        if not re.fullmatch('[a-f0-9]{32}', identifier) or name not in allowed:
            return PlainTextResponse('Not found', 404)
        path = runs_dir/identifier/name
        return FileResponse(path) if path.is_file() else PlainTextResponse('Not found', 404)

    app = Starlette(routes=[Route('/', home), Route('/api/config', config),
        Route('/api/presets', presets, methods=['GET','POST']), Route('/api/export', export, methods=['POST']),
        Route('/api/runs', start, methods=['POST']), Route('/api/runs/{identifier}', status),
        Route('/runs/{identifier}/{name}', artifact)], lifespan=lifespan)

    async def validate_requests(request, call_next):
        if request.method == 'POST':
            origin = request.headers.get('origin')
            if origin and urlsplit(origin).netloc != request.headers.get('host'):
                return JSONResponse({'error': 'Cross-origin writes are disabled'}, 403)
        try:
            return await call_next(request)
        except (ValueError, TypeError) as exc:
            return JSONResponse({'error': str(exc)}, 400)
    from starlette.middleware.base import BaseHTTPMiddleware
    app.add_middleware(BaseHTTPMiddleware, dispatch=validate_requests)
    return app
