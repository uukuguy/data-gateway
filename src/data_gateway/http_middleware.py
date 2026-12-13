"""HTTP Bearer authentication middleware with stat-cached access grant loading."""
import hashlib
import hmac
import os
from threading import Lock

from starlette.responses import JSONResponse

from .provider_access import access_scope, load_grants, parse_grants


class BearerMiddleware:
    def __init__(self, app, token, management_token=None, *, grants=None):
        self.app, self.token, self.management_token = app, token, management_token
        self.grant_path = os.getenv('DATA_GATEWAY_ACCESS_FILE') if grants is None else None
        self._grant_lock = Lock()
        self._grant_cache = None
        self.grants = parse_grants(grants) if grants is not None else {}
        if self.grant_path:
            self._current_grants()
        if token in self.grants or management_token in self.grants:
            raise ValueError('Scoped tokens must differ from instance and management tokens')

    def _grant_version(self):
        stat = os.stat(self.grant_path)
        return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)

    def _current_grants(self):
        if not self.grant_path:
            return self.grants
        # Request handlers and background validation share one versioned cache.
        with self._grant_lock:
            try:
                for _ in range(2):
                    version = self._grant_version()
                    if self._grant_cache is not None and self._grant_cache[0] == version:
                        return self._grant_cache[1]
                    grants = load_grants(self.grant_path)
                    if self._grant_version() != version:
                        continue
                    if self.token in grants or self.management_token in grants:
                        raise ValueError('Access grant conflicts with an instance credential')
                    self._grant_cache = (version, grants)
                    self.grants = grants
                    return grants
                raise ValueError('Access configuration changed while loading')
            except (OSError, ValueError):
                self._grant_cache = None
                raise

    async def __call__(self, scope, receive, send):
        grant = None
        grants = self.grants
        if self.grant_path and scope['type'] == 'http' and scope['path'] != '/health':
            try:
                grants = self._current_grants()
            except (OSError, ValueError):
                await JSONResponse({'error': 'access_configuration_unavailable'}, 503)(scope, receive, send)
                return
        if scope['type'] == 'http' and scope['path'].startswith('/admin/'):
            if not self.management_token:
                await JSONResponse({'error': 'Management access is not configured'}, 403)(scope, receive, send)
                return
            supplied = dict(scope.get('headers', [])).get(b'authorization', b'')
            if not hmac.compare_digest(supplied, ('Bearer ' + self.management_token).encode()):
                await JSONResponse({'error': 'unauthorized'}, 401)(scope, receive, send)
                return
        elif scope['type'] == 'http' and scope['path'] != '/health' and (self.token or grants or self.grant_path):
            supplied = dict(scope.get('headers', [])).get(b'authorization', b'')
            if not (self.token and hmac.compare_digest(supplied, ('Bearer ' + self.token).encode())):
                for credential, candidate in grants.items():
                    if hmac.compare_digest(supplied, ('Bearer ' + credential).encode()):
                        grant = candidate
                if grant is None:
                    await JSONResponse({'error': 'unauthorized'}, 401)(scope, receive, send)
                    return
        principal = hashlib.sha256(supplied).hexdigest() if grant is not None else None
        def still_authorized():
            try:
                return any(candidate == grant and
                           hmac.compare_digest(hashlib.sha256(('Bearer ' + token).encode()).hexdigest(), principal)
                           for token, candidate in self._current_grants().items())
            except (OSError, ValueError):
                return False

        with access_scope(grant, principal=principal, validate=still_authorized if grant else None):
            await self.app(scope, receive, send)
