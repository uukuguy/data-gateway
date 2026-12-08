"""Immutable streamed files scoped to one provider/source, with bounded downloads."""
import base64
from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import time
import uuid

from .artifact_contract import ArtifactMetadata, ArtifactChunk


class FileArtifacts:
    def __init__(self, root, namespace, *, max_file_bytes=256*1024*1024, max_total_bytes=1024*1024*1024):
        if not isinstance(namespace, str) or not namespace:
            raise ValueError('Artifact namespace is required')
        for value in (max_file_bytes, max_total_bytes):
            if type(value) is not int or value <= 0:
                raise ValueError('Positive byte budgets are required')
        self.namespace = namespace
        self.root = Path(root) / hashlib.sha256(namespace.encode()).hexdigest()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.max_file_bytes, self.max_total_bytes = max_file_bytes, max_total_bytes

    @contextmanager
    def _lock(self):
        fd = os.open(self.root / 'files.lock', os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def _path(self, identity, suffix):
        if not isinstance(identity, str) or not re.fullmatch('[0-9a-f]{32}', identity):
            raise ValueError('Invalid artifact reference')
        return self.root / (identity + suffix)

    def _describe(self, identity):
        path = self._path(identity, '.json')
        try:
            meta = json.loads(path.read_text())
        except (OSError, ValueError) as error:
            raise ValueError('Artifact unavailable') from error
        if not isinstance(meta, dict):
            raise ValueError('Artifact metadata must be an object')
        if meta.get('namespace') != self.namespace or meta.get('artifact_id') != identity:
            raise ValueError('Artifact identity mismatch')
        public = ArtifactMetadata.model_validate({k: v for k, v in meta.items() if k != 'namespace'}).model_dump()
        if time.time() >= public['expires_at']:
            raise ValueError('Artifact expired')
        data = self._path(identity, '.data')
        if not data.is_file() or data.stat().st_size != meta['size_bytes']:
            raise ValueError('Artifact data unavailable or corrupt')
        return public

    def describe(self, identity):
        with self._lock():
            return self._describe(identity)

    def put(self, chunks, *, name, media_type, provenance=None, ttl_seconds=86400):
        if not isinstance(name, str) or not name or len(name) > 200 or Path(name).name != name or any(c in name for c in '\\ /\r\n\0'):
            raise ValueError('A plain artifact filename is required')
        if not isinstance(media_type, str) or not media_type or len(media_type) > 100:
            raise ValueError('A media type is required')
        if type(ttl_seconds) is not int or not 0 < ttl_seconds <= 365*86400:
            raise ValueError('Artifact retention must be within one year')
        provenance = json.loads(json.dumps(provenance or {}, allow_nan=False))
        identity = uuid.uuid4().hex
        partial, data, metadata = [self._path(identity, suffix) for suffix in ('.part', '.data', '.json')]
        with self._lock():
            self._cleanup()
            total = sum(p.stat().st_size for p in self.root.glob('*.data'))
            digest, size = hashlib.sha256(), 0
            try:
                fd = os.open(partial, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(fd, 'wb') as output:
                    for chunk in chunks:
                        if not isinstance(chunk, bytes):
                            raise ValueError('Artifact chunks must be bytes')
                        size += len(chunk)
                        if size > self.max_file_bytes or total + size > self.max_total_bytes:
                            raise ValueError('Artifact storage budget exceeded')
                        digest.update(chunk)
                        output.write(chunk)
                    output.flush()
                    os.fsync(output.fileno())
                created = time.time()
                meta = {'artifact_id': identity, 'namespace': self.namespace, 'name': name,
                        'media_type': media_type, 'size_bytes': size, 'sha256': digest.hexdigest(),
                        'created_at': created, 'expires_at': created + ttl_seconds, 'provenance': provenance}
                partial.replace(data)
                with metadata.open('x') as output:
                    os.fchmod(output.fileno(), 0o600)
                    json.dump(meta, output, ensure_ascii=False, allow_nan=False)
                    output.flush()
                    os.fsync(output.fileno())
                return self._describe(identity)
            except BaseException:
                for path in (partial, data, metadata):
                    path.unlink(missing_ok=True)
                raise

    def read(self, identity, *, offset=0, limit=65536):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 2_097_152:
            raise ValueError('Invalid artifact read bounds')
        with self._lock():
            meta = self._describe(identity)
            if offset > meta['size_bytes']:
                raise ValueError('Offset exceeds artifact size')
            with self._path(identity, '.data').open('rb') as source:
                source.seek(offset)
                chunk = source.read(limit)
            end = offset + len(chunk)
            return ArtifactChunk(**meta, offset=offset, data_base64=base64.b64encode(chunk).decode(),
                                 next_offset=end if end < meta['size_bytes'] else None).model_dump()

    def discard(self, identity):
        """Remove a caller-owned uncommitted file; not exposed as a download tool."""
        with self._lock():
            metadata = self._path(identity, '.json')
            meta = json.loads(metadata.read_text())
            if meta.get('namespace') != self.namespace or meta.get('artifact_id') != identity:
                raise ValueError('Artifact identity mismatch')
            self._path(identity, '.data').unlink(missing_ok=True)
            metadata.unlink()

    def _cleanup(self):
        # Caller holds the namespace lock, excluding active writers and readers.
        removed = 0
        for partial in self.root.glob('*.part'):
            partial.unlink()
        for data in self.root.glob('*.data'):
            if not data.with_suffix('.json').exists():
                data.unlink()
        for path in self.root.glob('*.json'):
            try:
                meta = json.loads(path.read_text())
                expiry = meta.get('expires_at')
                if (not re.fullmatch('[0-9a-f]{32}', path.stem)
                        or type(expiry) not in (int, float) or not math.isfinite(expiry)
                        or meta.get('namespace') != self.namespace or meta.get('artifact_id') != path.stem
                        or time.time() < expiry):
                    continue
            except (ValueError, KeyError, TypeError, AttributeError):
                # Keep ambiguous metadata and its bytes; never guess deletion ownership.
                continue
            self._path(path.stem, '.data').unlink(missing_ok=True)
            path.unlink()
            removed += 1
        return {'removed': removed}

    def cleanup(self):
        with self._lock():
            return self._cleanup()
