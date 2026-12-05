from base64 import b64decode
import hashlib
import json
from zipfile import ZipFile

from starlette.testclient import TestClient

from data_gateway.service import Gateway
from data_gateway.server import BearerMiddleware, create_server


def test_source_sync_authorization_and_version_transition(tmp_path, monkeypatch):
    from data_gateway import debug_source, instance_identity

    prefix = tmp_path / '.venv'
    monkeypatch.setattr(instance_identity.sys, 'prefix', str(prefix))
    monkeypatch.setattr(instance_identity, '__file__', str(prefix / 'site-packages/instance_identity.py'))
    monkeypatch.setenv('DATA_GATEWAY_STATE_DIR', str(tmp_path / 'state'))
    cfg = tmp_path / 'gateway.json'
    cfg.write_text('{}')
    headers = {'Host': 'localhost:8000', 'Accept': 'application/json, text/event-stream'}
    a, b = 'a' * 64, 'b' * 64

    def start(digest, source):
        files = {'src/data_gateway/example.py': source, 'config/credentials.py': b'private'}
        for name, content in files.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        manifest = {'source_sha256': digest, 'files_sha256': {
            name: hashlib.sha256(content).hexdigest() for name, content in files.items()}}
        (tmp_path / 'release.json').write_text(json.dumps(manifest))
        debug_source.build_source_bundle(tmp_path, manifest)
        with ZipFile(tmp_path / debug_source.BUNDLE_NAME) as bundle:
            assert 'config/credentials.py' not in bundle.namelist()
        server = create_server(Gateway.from_file(cfg))
        return TestClient(BearerMiddleware(server.streamable_http_app(), 'ordinary', grants={
            'reader': {'providers': ['grid-default'], 'debug_source_read': True},
        }))

    def rpc(client, method, params, token='reader'):
        response = client.post('/mcp', headers=headers | {'Authorization': 'Bearer ' + token},
            json={'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params})
        return response.raise_for_status().json()['result']

    def initialize(client, token='reader'):
        return rpc(client, 'initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
            'clientInfo': {'name': 'test', 'version': '1'}}, token)['capabilities']['experimental']

    def read(client, digest, part, token='reader'):
        return json.loads(rpc(client, 'resources/read', {
            'uri': f'gateway://debug-source/v1/{digest}/{part}'}, token)['contents'][0]['text'])

    code_a = b'print("A")\n' * 12000
    with start(a, code_a) as client:
        hello = initialize(client)
        assert hello['data-gateway/identity']['source_sha256'] == a
        assert hello['data-gateway/debug-source']['version'] == 'gateway-debug-source/1'
        assert 'data-gateway/debug-source' not in initialize(client, 'ordinary')
        assert read(client, a, 'manifest', 'ordinary')['error']['code'] == 'access_denied'
        first = read(client, a, 'manifest')
        from jsonschema import Draft202012Validator
        contract = json.loads(rpc(client, 'resources/read', {
            'uri': hello['data-gateway/debug-source']['contract_uri']})['contents'][0]['text'])
        validator = Draft202012Validator(contract)
        validator.validate(first)
        assert first['chunk_count'] > 1
        parts = []
        for index in range(first['chunk_count']):
            chunk = read(client, a, str(index))
            validator.validate(chunk)
            assert chunk['archive_sha256'] == first['archive_sha256']
            assert chunk['offset'] == index * first['chunk_bytes']
            assert chunk['eof'] == (index == first['chunk_count'] - 1)
            parts.append(b64decode(chunk['data_base64'], validate=True))
        archive = b''.join(parts)
        assert len(archive) == first['archive_bytes']
        assert hashlib.sha256(archive).hexdigest() == first['archive_sha256']
        assert archive == (tmp_path / debug_source.BUNDLE_NAME).read_bytes()
        assert read(client, a, '999')['error']['code'] == 'invalid_request'
    with start(b, b'print("B")\n') as client:
        assert initialize(client)['data-gateway/identity']['instance_id'] == hello['data-gateway/identity']['instance_id']
        assert read(client, a, '0')['error']['code'] == 'version_missing'
        assert read(client, b, 'manifest')['archive_sha256'] != first['archive_sha256']
    with start(a, code_a) as client:
        assert read(client, a, 'manifest') == first
