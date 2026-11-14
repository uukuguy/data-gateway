#!/usr/bin/env python3
"""Export gateway-owned connection files; never edit consumer applications."""
import json
from pathlib import Path
import os
import tempfile

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / 'runtime/connections'
PROFILES = [
    ('local-integration.json', '本机联调（应用运行在宿主机）', 'runtime/integration/service/connection.json', 'http://127.0.0.1:18001/mcp'),
    ('local-integration-container.json', '本机联调（应用运行在本机容器）', 'runtime/integration/service/connection.json', 'http://host.docker.internal:18001/mcp'),
    ('remote-integration.json', '内网联调（研发服务器）', 'runtime/rd-gateway/connection.json', 'http://192.168.72.63:18001/mcp'),
    ('development.json', '网关自身研发（宿主机，允许实验和重启）', 'runtime/development-gateway/connection.json', 'http://127.0.0.1:18003/mcp'),
    ('development-container.json', '网关自身研发（本机容器）', 'runtime/development-gateway/connection.json', 'http://host.docker.internal:18003/mcp'),
]


def main():
    # Read and validate every source before replacing any exported credential file.
    prepared = []
    for filename, title, source, url in PROFILES:
        config = json.loads((ROOT / source).read_text())
        authorization = config.get('headers', {}).get('Authorization', '')
        if not authorization.startswith('Bearer ') or not authorization[7:]:
            raise ValueError('Missing authentication in ' + source)
        prepared.append((filename, title, {'name': title, 'transport': 'streamable-http',
                                         'url': url, 'headers': config['headers']}))
    TARGET.mkdir(parents=True, exist_ok=True)
    TARGET.chmod(0o700)
    # These independently deployed instances own their credentials; retain them on export.
    for filename in ('synthetic-local.json', 'sanqu-development.json'):
        connection = TARGET / filename
        if connection.exists():
            config = json.loads(connection.read_text())
            authorization = config.get('headers', {}).get('Authorization', '')
            if not authorization.startswith('Bearer ') or not authorization[7:]:
                raise ValueError('Missing authentication in ' + filename)
            prepared.append((filename, config['name'], config))
    index = []
    for filename, title, config in prepared:
        fd, temporary = tempfile.mkstemp(dir=TARGET, prefix='.connection-')
        try:
            with os.fdopen(fd, 'w') as stream:
                json.dump(config, stream, ensure_ascii=False, indent=2)
                stream.write('\n')
            Path(temporary).replace(TARGET / filename)
        finally:
            Path(temporary).unlink(missing_ok=True)
        index.append({'file': filename, 'description': title, 'url': config['url']})
    (TARGET / 'index.json').write_text(json.dumps({'connections': index,
        'note': '本机联调及时更新；内网联调阶段性更新。切换后重新连接并刷新工具发现。'}, ensure_ascii=False, indent=2) + '\n')
    print('Exported ' + str(len(index)) + ' protected connection files to ' + str(TARGET))


if __name__ == '__main__':
    main()
