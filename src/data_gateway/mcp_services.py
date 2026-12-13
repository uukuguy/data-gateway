"""Private registry for independently mounted MCP servers."""
import asyncio
import copy
import fcntl
import hashlib
import json
import os
import re
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from .mcp_provider_connection import connect_mcp_provider


async def probe(url, headers):
    async with connect_mcp_provider(url, headers=headers) as owner:
        session = owner.session
        caps = session.get_server_capabilities()
        capabilities = caps.model_dump(mode='json', exclude_none=True) if caps else {}
        catalogs = {}
        for kind in ('tools', 'resources', 'resource_templates', 'prompts'):
            items, cursor, seen = [], None, set()
            if ('resources' if kind == 'resource_templates' else kind) in capabilities:
                for _ in range(32):
                    page = await getattr(session, 'list_' + kind)(**({'cursor': cursor} if cursor else {}))
                    items.extend(x.model_dump(mode='json', exclude_none=True) for x in getattr(page, 'resourceTemplates' if kind == 'resource_templates' else kind))
                    if len(items) > 2048:
                        raise ValueError('Catalog too large')
                    cursor = page.nextCursor
                    if not cursor:
                        break
                    if cursor in seen:
                        raise ValueError('Repeated cursor')
                    seen.add(cursor)
                else:
                    raise ValueError('Catalog page limit exceeded')
            catalogs[kind] = items
        contract = json.dumps({'server': owner.server_info, 'capabilities': capabilities, 'catalogs': catalogs}, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
        return {'server': owner.server_info, 'capabilities': capabilities, 'counts': {k: len(v) for k, v in catalogs.items()}, 'contract_revision': hashlib.sha256(contract.encode()).hexdigest()}


class Registry:
    def __init__(self, root, probe_fn=None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.root, 0o700)
        self.path = self.root / 'mcp_services.json'
        self.probe = probe_fn or probe

    @contextmanager
    def _locked(self):
        fd = os.open(self.root / 'mcp_services.lock', os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def _read(self):
        if not self.path.exists():
            return {}
        if self.path.stat().st_size > 1024 * 1024:
            raise ValueError('Registry too large')
        return json.loads(self.path.read_text())

    def _write(self, data):
        content = json.dumps(data, ensure_ascii=False).encode()
        if len(content) > 1024 * 1024 or len(data) > 128:
            raise ValueError('Registry limit exceeded')
        fd, path = tempfile.mkstemp(dir=self.root, prefix='.services-')
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.replace(path, self.path)
        finally:
            if os.path.exists(path):
                os.unlink(path)

    @staticmethod
    def _public(item):
        return {k: copy.deepcopy(v) for k, v in item.items() if k not in ('url', 'headers', 'revision')}

    def list_public(self, allowed_ids=None):
        with self._locked():
            items = self._read().values()
            return [self._public(x) for x in items if x['enabled'] and (allowed_ids is None or x['service_id'] in allowed_ids)]

    def resolve(self, service_id):
        with self._locked():
            item = self._read().get(service_id)
            if not item or not item['enabled']:
                raise KeyError(service_id)
            return {k: copy.deepcopy(item[k]) for k in ('url', 'headers', 'revision')}

    def revision_guard(self, service_id, revision):
        """Check each streamed chunk without decoding the registry on every read."""
        checked = None

        def current():
            nonlocal checked
            try:
                stat = self.path.stat()
                version = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
                if checked != version:
                    if self.resolve(service_id)['revision'] != revision:
                        return False
                    checked = version
                return True
            except (KeyError, OSError, ValueError):
                return False

        return current

    async def manage(self, payload):
        action = payload.get('action')
        if action == 'list':
            with self._locked():
                return {'services': [self._public(x) for x in self._read().values()]}
        sid = payload.get('service_id', '')
        if not isinstance(sid, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', sid):
            raise ValueError('Invalid service id')
        if action == 'register':
            url = payload.get('url', '')
            try:
                parts = urlsplit(url)
                valid = parts.scheme in ('http', 'https') and parts.hostname and not parts.username and not parts.password and not parts.fragment and parts.port != 0
            except (ValueError, TypeError):
                valid = False
            headers = payload.get('headers') or {}
            auth = payload.get('authorization')
            if not valid or not isinstance(headers, dict) or any(not isinstance(k, str) or not isinstance(v, str) or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", k) or k.lower() in {'host', 'content-length', 'connection', 'transfer-encoding', 'cookie', 'proxy-authorization'} or '\n' in k + v or '\r' in k + v for k, v in headers.items()) or (auth and headers) or (auth is not None and not isinstance(auth, str)):
                raise ValueError('Invalid service connection')
            if auth:
                headers = {'Authorization': auth}
            name = payload.get('name')
            if not isinstance(name, str) or not name.strip() or len(name) > 256 or not isinstance(payload.get('enabled', True), bool):
                raise ValueError('Invalid service name')
            item = {'service_id': sid, 'name': name, 'description': str(payload.get('description') or '')[:2048], 'url': url, 'headers': headers, 'route': '/mcp/services/' + sid, 'enabled': payload.get('enabled', True), 'revision': uuid.uuid4().hex}
        elif action == 'refresh':
            with self._locked():
                item = self._read().get(sid)
            if not item:
                raise KeyError(sid)
        else:
            with self._locked():
                data = self._read()
                if sid not in data:
                    raise KeyError(sid)
                if action == 'remove':
                    del data[sid]
                elif action == 'set_enabled':
                    if not isinstance(payload.get('enabled'), bool):
                        raise ValueError('Invalid enabled state')
                    data[sid]['enabled'] = payload['enabled']
                    data[sid]['revision'] = uuid.uuid4().hex
                else:
                    raise ValueError('Invalid action')
                self._write(data)
                return {'ok': True}
        try:
            observation = await self.probe(item['url'], item['headers'])
        except Exception:
            if action == 'register':
                raise ValueError('MCP service inspection failed') from None
            with self._locked():
                data = self._read()
                if sid in data and data[sid]['revision'] == item['revision']:
                    data[sid]['status'] = 'unreachable'
                    self._write(data)
            return {'ok': False, 'error': 'MCP service inspection failed'}
        previous_contract = item.get('contract_revision')
        item.update(observation, status='healthy', observed_at=datetime.now(timezone.utc).isoformat())
        with self._locked():
            data = self._read()
            if action == 'register' and sid in data:
                raise ValueError('Service already exists')
            if action == 'refresh' and (sid not in data or data[sid]['revision'] != item['revision']):
                raise ValueError('Service changed during inspection')
            if action == 'refresh' and previous_contract != item.get('contract_revision'):
                item['revision'] = uuid.uuid4().hex
            data[sid] = item
            self._write(data)
        return {'ok': True, 'service': self._public(item)}
