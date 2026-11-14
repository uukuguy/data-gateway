"""Bounded persistent Java bridge and read-only national model normalization."""
import json
import os
import re
import selectors
import subprocess
import threading
import time

from .planning import positive

SERVICES = {'dcloud.model.common.ConModel', *('dcloud.model.dev.' + name for name in
            ('GenerateDevModel', 'TransformDevModel', 'TransmitDevModel', 'DcDevModel', 'DistributeDevModel'))}
IDENTIFIER = re.compile(r'[A-Z][A-Z0-9_]{0,127}\Z')
MARKER = b'NATIONAL_BUS_RESULT '
BRIDGE_FAILURE_REASONS = frozenset({'source_timeout', 'source_busy', 'bridge_exited',
    'bridge_closed_before_response', 'source_response_limit', 'source_protocol_error',
    'bridge_transport_error'})


class BridgeError(RuntimeError):
    def __init__(self, reason, source_code=None):
        super().__init__(reason)
        self.reason = reason
        self.source_code = source_code


class JavaBridge:
    """One SDK process per bridge, serialized calls, bounded I/O, no automatic retry."""
    def __init__(self, command, *, cwd=None, max_output_bytes=2_162_688):
        if not isinstance(command, (list, tuple)) or not command or any(not isinstance(c, str) for c in command):
            raise ValueError('An explicit argument vector is required')
        self.command, self.cwd = list(command), cwd
        self.max_output_bytes = positive(max_output_bytes, 'max_output_bytes')
        self.process = None
        self.lock = threading.Lock()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        if self.process is not None:
            process, self.process = self.process, None
            if process.poll() is None:
                process.kill()
            process.wait()
            process.stdin.close()
            process.stdout.close()

    def call(self, request, timeout_seconds):
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or timeout_seconds <= 0:
            raise ValueError('A positive request deadline is required')
        data = json.dumps(request, ensure_ascii=True, allow_nan=False).encode() + b'\n'
        if len(data) > 65536:
            raise ValueError('Bridge request exceeds 64KiB')
        deadline = time.monotonic() + timeout_seconds
        if not self.lock.acquire(timeout=timeout_seconds):
            raise BridgeError('source_busy')
        try:
            if self.process is None:
                self.process = subprocess.Popen(self.command, cwd=self.cwd, stdin=subprocess.PIPE,
                                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0)
            if self.process.poll() is not None:
                raise BridgeError('bridge_exited')
            # Small bounded request; nonblocking write also obeys the request deadline.
            os.set_blocking(self.process.stdin.fileno(), False)
            os.set_blocking(self.process.stdout.fileno(), False)
            with selectors.DefaultSelector() as selector:
                selector.register(self.process.stdin, selectors.EVENT_WRITE)
                selector.register(self.process.stdout, selectors.EVENT_READ)
                pending, received, line = memoryview(data), 0, bytearray()
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise BridgeError('source_timeout')
                    for key, event in selector.select(remaining):
                        if event & selectors.EVENT_WRITE:
                            written = os.write(key.fd, pending)
                            pending = pending[written:]
                            if not pending:
                                selector.unregister(self.process.stdin)
                        else:
                            chunk = os.read(key.fd, 32768)
                            if not chunk:
                                raise BridgeError('bridge_closed_before_response')
                            received += len(chunk)
                            if received > self.max_output_bytes:
                                raise BridgeError('source_response_limit')
                            line.extend(chunk)
                            while b'\n' in line:
                                content, _, rest = line.partition(b'\n')
                                line = bytearray(rest)
                                if content.startswith(MARKER):
                                    result = json.loads(content[len(MARKER):])
                                    if not isinstance(result, dict):
                                        raise BridgeError('source_protocol_error')
                                    return result
        except Exception as error:
            self.close()
            if isinstance(error, BridgeError):
                raise
            raise BridgeError('bridge_transport_error') from error

        finally:
            self.lock.release()


class ModelReader:
    def __init__(self, call):
        self.call = call

    def query(self, service, table, columns, *, filters=None, page_index=1, page_size=50, timeout_seconds=10, query_class='model_detail',max_page_rows=200):
        if service not in SERVICES:
            raise ValueError('Service is not in the accepted national model set')
        if not isinstance(table, str) or not IDENTIFIER.fullmatch(table):
            raise ValueError('Invalid source table')
        if not isinstance(columns, list) or not 1 <= len(columns) <= 128 or len(set(columns)) != len(columns) or any(
                not isinstance(c, str) or not IDENTIFIER.fullmatch(c) for c in columns):
            raise ValueError('Explicit unique source columns are required')
        positive(page_index, 'page_index')
        positive(page_size, 'page_size')
        if max_page_rows not in {200,1000} or page_size > max_page_rows or page_index > 1_000_000:
            raise ValueError('Model page exceeds budget')
        filters = {} if filters is None else filters
        if not isinstance(filters, dict) or len(filters) > 10:
            raise ValueError('At most ten equality conditions are supported')
        conditions = []
        for field, value in filters.items():
            if field not in columns or not isinstance(value, str) or len(value) > 256 or any(ord(c) < 32 for c in value):
                raise ValueError('Filter must use an explicitly selected field and bounded value')
            conditions.append(field + "='" + value.replace("'", "''") + "'")
        params = {'tableName': table, 'propertyList': ','.join(columns), 'pageSize': page_size,
                  'pageIndex': page_index, 'orderStr': 'ID ASC'}
        if conditions:
            params['filter'] = ' AND '.join(conditions)
        envelope = self.call({'service': service, 'method': 'getDataList', 'params': params, 'query_class':query_class}, timeout_seconds)
        if envelope.get('success') is not True:
            raise BridgeError('source_proxy_error')
        try:
            packet = json.loads(envelope['body']) if isinstance(envelope.get('body'), str) else envelope['body']
            code = str(packet.get('code'))
            if code not in {'200', '302'}:
                raise BridgeError('source_business_error', source_code=code)
            data = packet.get('data')
            data = json.loads(data) if isinstance(data, str) else data
            if code == '302':
                data = {'count': 0, 'values': []}
            count, values = data['count'], data['values']
            if type(count) is not int or count < 0 or not isinstance(values, list) or len(values) > page_size:
                raise BridgeError('source_protocol_error')
            offset = (page_index - 1) * page_size
            if len(values) != min(page_size, max(0, count - offset)):
                raise BridgeError('source_page_count_mismatch')
            rows, codes, code_only = [], [], set()
            for record in values:
                if not isinstance(record, dict) or set(record) - set(columns):
                    raise BridgeError('source_unexpected_fields')
                row, original = {}, {}
                for key, cell in record.items():
                    if isinstance(cell, dict):
                        original[key] = cell.get('code')
                        if 'value' in cell:
                            row[key] = cell['value']
                        elif isinstance(cell.get('code'), str) and cell['code']:
                            row[key] = cell['code']
                            code_only.add(key)
                        else:
                            raise BridgeError('source_invalid_cell')
                    else:
                        row[key] = original[key] = cell
                rows.append(row)
                codes.append(original)
            return {'rows': rows, 'codes': codes, 'reported_count': count,
                    'next_page': page_index + 1 if offset + len(values) < count else None,
                    'code_only_fields': sorted(code_only), 'source_accessed': True,
                    'transaction_snapshot_verified': False, 'service': service, 'table': table}
        except BridgeError:
            raise
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            raise BridgeError('source_protocol_error') from error

class HTTPBridge:
    """Authenticated internal bridge; source credentials never enter tool arguments."""
    def __init__(self, config):
        from urllib.parse import urlsplit
        self.url = config.get('url', '').rstrip('/')
        parsed = urlsplit(self.url)
        if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError('An explicit internal bridge URL is required')
        self.token_file = config.get('token_file')

    def call(self, request, timeout_seconds):
        from pathlib import Path
        from urllib.request import Request, build_opener, ProxyHandler
        from urllib.error import HTTPError
        try:
            token = Path(self.token_file).read_text().strip()
            if not token:
                raise ValueError('Empty bridge token')
            payload = json.dumps(request, ensure_ascii=True, allow_nan=False).encode()
            if len(payload) > 65536:
                raise ValueError('Bridge request exceeds budget')
            req = Request(self.url + '/call', data=payload, headers={'Authorization': 'Bearer ' + token,
                          'Content-Type': 'application/json',
                          'X-National-Timeout-Seconds': str(min(timeout_seconds, 120))}, method='POST')
            with build_opener(ProxyHandler({})).open(req, timeout=timeout_seconds) as response:
                raw = response.read(2_162_689)
            if len(raw) > 2_162_688:
                raise BridgeError('source_response_limit')
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise BridgeError('source_protocol_error')
            return result
        except BridgeError:
            raise
        except HTTPError as error:
            reason = None
            try:
                raw = error.read(4097)
                packet = json.loads(raw) if len(raw) <= 4096 else None
                if (error.code == 502 and isinstance(packet, dict)
                        and packet.get('success') is False
                        and packet.get('error') in BRIDGE_FAILURE_REASONS):
                    reason = packet['error']
            except (ValueError, TypeError, OSError):
                pass
            finally:
                error.close()
            raise BridgeError(reason or 'bridge_unavailable') from None
        except Exception as error:
            raise BridgeError('bridge_unavailable') from error


def query_sql(call, table, columns, sql, *, page_index=1, page_size=50, timeout_seconds=10, query_class='metadata'):
    """Only provider-generated SQL reaches this internal adapter; no public SQL argument."""
    request = {'service': 'dcloud.model.common.ConModel', 'method': 'getDataListBySQL', 'query_class':query_class,
               'params': {'sql': sql, 'tablenameeng': table, 'pageIndex': page_index, 'pageSize': page_size}}
    reader = ModelReader(lambda ignored, timeout: call(request, timeout))
    return reader.query('dcloud.model.common.ConModel', table, columns,
                        page_index=page_index, page_size=page_size, timeout_seconds=timeout_seconds)
