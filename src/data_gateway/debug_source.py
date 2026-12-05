"""Packaged debug source transfer over an explicitly authorized MCP resource."""
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import re
from zipfile import BadZipFile, ZIP_STORED, ZipFile, ZipInfo


CAPABILITY = 'data-gateway/debug-source'
VERSION = 'gateway-debug-source/1'
BUNDLE_NAME = 'debug-source-v1.zip'
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
CHUNK_BYTES = 128 * 1024
DIGEST = re.compile(r'[0-9a-f]{64}')
DECLARATION = {
    'version': VERSION,
    'transport': 'resources/read',
    'contract_uri': 'gateway://debug-source/v1/contract',
    'manifest_uri_template': 'gateway://debug-source/v1/{source_sha256}/manifest',
    'chunk_uri_template': 'gateway://debug-source/v1/{source_sha256}/{index}',
    'archive_format': 'zip',
    'chunk_bytes': CHUNK_BYTES,
    'max_archive_bytes': MAX_ARCHIVE_BYTES,
}


def shared_files(manifest):
    selected = {}
    for name, digest in sorted(manifest['files_sha256'].items()):
        path = PurePosixPath(name)
        parts = path.parts
        if (name != path.as_posix() or '\\' in name or path.is_absolute()
                or any(p == '..' or p.startswith('.') for p in parts)):
            continue
        gateway = parts[:2] == ('src', 'data_gateway') and len(parts) > 2
        provider = len(parts) > 3 and parts[0] == 'providers' and parts[2] == 'src'
        if (gateway or provider) and path.suffix in {'.py', '.js', '.ts', '.tsx', '.css', '.html', '.mjs'}:
            if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
                raise ValueError('Invalid release file checksum')
            selected[name] = digest
    return selected


def build_source_bundle(root, manifest, *, output=None):
    root = Path(root).resolve()
    digest = manifest['source_sha256']
    files = shared_files(manifest)
    if not DIGEST.fullmatch(digest) or not files:
        raise ValueError('Missing release source identity or files')
    target = Path(output) if output is not None else root / BUNDLE_NAME
    content = BytesIO()
    with ZipFile(content, 'w', compression=ZIP_STORED) as zip_file:
        for name, expected in files.items():
            source = (root / name).resolve()
            if not source.is_relative_to(root):
                raise ValueError('Release source path is outside the package')
            with source.open('rb') as stream:
                data = stream.read(MAX_ARCHIVE_BYTES + 1)
            if content.tell() + len(data) > MAX_ARCHIVE_BYTES:
                raise ValueError('Debug source archive exceeds size limit')
            if sha256(data).hexdigest() != expected:
                raise ValueError(f'Release file checksum differs: {name}')
            zip_file.writestr(ZipInfo(name), data)
        index = {'manifest_version': 1, 'source_sha256': digest, 'files_sha256': files}
        zip_file.writestr(ZipInfo('release.json'), json.dumps(index, sort_keys=True, separators=(',', ':')))
    if content.tell() > MAX_ARCHIVE_BYTES:
        raise ValueError('Debug source archive exceeds size limit')
    target.write_bytes(content.getbuffer())
    return target


def load_bundle(root, source_sha256):
    """Capture one immutable archive for this server process."""
    try:
        manifest = json.loads((root / 'release.json').read_text(encoding='utf-8'))
        expected = shared_files(manifest)
        with (root / BUNDLE_NAME).open('rb') as stream:
            archive = stream.read(MAX_ARCHIVE_BYTES + 1)
        if not expected or not 0 < len(archive) <= MAX_ARCHIVE_BYTES:
            return None
        with ZipFile(BytesIO(archive)) as bundle:
            names = [*expected, 'release.json']
            if bundle.namelist() != names or any(i.compress_type != ZIP_STORED for i in bundle.infolist()):
                return None
            index = json.loads(bundle.read('release.json'))
            if index != {'manifest_version': 1, 'source_sha256': source_sha256, 'files_sha256': expected}:
                return None
            if any(sha256(bundle.read(name)).hexdigest() != digest for name, digest in expected.items()):
                return None
        return archive, sha256(archive).hexdigest()
    except (OSError, ValueError, TypeError, KeyError, AttributeError, BadZipFile, RuntimeError):
        return None


def error_response(code):
    return {'version': VERSION, 'status': 'error', 'error': {'code': code}}


def read_source(source_sha256, part, *, active_digest, bundle, authorized):
    if not authorized:
        return error_response('access_denied')
    if not DIGEST.fullmatch(source_sha256) or not re.fullmatch(r'manifest|0|[1-9][0-9]{0,2}', part):
        return error_response('invalid_request')
    if source_sha256 != active_digest:
        return error_response('version_missing')
    if bundle is None:
        return error_response('temporarily_unavailable')
    archive, archive_sha256 = bundle
    count = (len(archive) + CHUNK_BYTES - 1) // CHUNK_BYTES
    common = {'version': VERSION, 'status': 'ok', 'source_sha256': source_sha256,
              'archive_sha256': archive_sha256}
    if part == 'manifest':
        return {**common, 'kind': 'manifest', 'archive_format': 'zip', 'archive_bytes': len(archive),
                'chunk_bytes': CHUNK_BYTES, 'chunk_count': count}
    index = int(part)
    if index >= count:
        return error_response('invalid_request')
    offset = index * CHUNK_BYTES
    return {**common, 'kind': 'chunk', 'index': index, 'offset': offset, 'eof': index == count - 1,
            'data_base64': b64encode(archive[offset:offset + CHUNK_BYTES]).decode('ascii')}
