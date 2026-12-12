"""Unified measurement access; diagnostic transport is explicitly configured."""
from datetime import datetime
import json
import math
import re
import socket
import time

from data_gateway.contracts import CHINA, parse_time

METHODS = {
    'dcloud.bigdata.measure.ConMeasureHis': {
        'PwrgridConMeasure', 'PlantConMeasure', 'SubstationConMeasure', 'SectionConMeasure',
        'HvdcsysConMeasure', 'ConverterConMeasure', 'ConversubstationConMeasure',
        'ConnectionLineConMeasure', 'EsunitConMeasure', 'GenericConMeasure', 'IndustryConMeasure'},
    'dcloud.bigdata.measure.DevMeasureHis': {
        'GeneratorDevMeasure', 'AclineDevMeasure', 'DclineDevMeasure', 'BusbarDevMeasure',
        'TransformerWindDevMeasure', 'BreakerDevMeasure', 'DisconnectDevMeasure', 'GroundDisDevMeasure',
        'ShuntReactorDevMeasure', 'ShuntCapacitorDevMeasure', 'SeriesCapacitorDevMeasure',
        'SeriesReactorDevMeasure', 'SvcDevMeasure', 'SvgDevMeasure', 'SyncCondenserDevMeasure', 'PwrgridMeasure', 'PwrgridFMeasure'},
    'dcloud.bigdata.measure.CalculateConMeasHis': {
        'PwrgridCalConMeas', 'PlantCalConMeas', 'SubstationCalConMeas', 'SectionCalConMeas',
        'HvdcsysCalConMeas', 'ConverterCalConMeas', 'ConversubstationCalConMeas',
        'ConnectionLineCalConMeas', 'EsunitCalConMeas', 'GenericCalConMeas'},
    'dcloud.bigdata.measure.CalculateDevMeasHis': {
        'GeneratorCalDevMeasure', 'AclineCalDevMeasure', 'DclineCalDevMeasure', 'BusbarCalDevMeasure',
        'TransformerWindCalDevMeasure', 'BreakerCalDevMeasure', 'DisconnectCalDevMeasure',
        'GroundDisCalDevMeasure', 'ShuntReactorCalDevMeasure', 'ShuntCapacitorCalDevMeasure',
        'SeriesCapacitorCalDevMeasure', 'SeriesReactorCalDevMeasure', 'SvcCalDevMeasure', 'SvgCalDevMeasure'},
}
PROMPT = re.compile(rb'(?:^|\r?\n)dubbo>[ \t\r\n]*$')


from data_gateway.source_errors import SourceError


def reject_number(value):
    raise ValueError('non-finite JSON number')


def parse_payload(raw):
    prompt = PROMPT.search(raw)
    if not prompt:
        raise SourceError('source_protocol_error', 'Missing response terminator')
    text = raw[:prompt.start()].decode('utf-8').strip()
    text = re.sub(r'^dubbo>[ \t]*(?:\r?\n)?', '', text).lstrip()
    text = re.sub(r'\r?\nelapsed: \d+ ms\.\s*$', '', text)
    decoder = json.JSONDecoder(parse_constant=reject_number)
    # Provider serializes MeasDev objects as map keys; normalize only parsed keys.
    while True:
        try:
            payload = decoder.decode(text)
            break
        except json.JSONDecodeError as error:
            if text[error.pos:error.pos + 1] != '{' or error.msg != 'Expecting property name enclosed in double quotes':
                raise SourceError('source_protocol_error', 'Malformed measurement response') from error
            try:
                key, end = decoder.raw_decode(text, error.pos)
            except ValueError as nested:
                raise SourceError('source_protocol_error', 'Invalid object map key') from nested
            if not isinstance(key, dict) or not text[end:].lstrip().startswith(':'):
                raise SourceError('source_protocol_error', 'Invalid object map key')
            text = text[:error.pos] + json.dumps(json.dumps(key, ensure_ascii=False)) + text[end:]
    if not isinstance(payload, dict) or type(payload.get('code')) is not int:
        raise SourceError('source_protocol_error', 'Missing source business code')
    if payload['code'] == 302:
        return {}
    if payload['code'] != 200:
        raise SourceError('source_business_error', f"Source code={payload['code']}: {payload.get('message', '')}")
    if not isinstance(payload.get('result'), dict):
        raise SourceError('source_protocol_error', 'Result must be an object map')
    return payload['result']


class DubboDiagnosticTransport:
    def __init__(self, config):
        self.config = config

    def invoke(self, service, method, request, timeout=None):
        if method not in METHODS.get(service, set()):
            raise SourceError('method_not_supported', 'Service method is not registered')
        command = f'invoke {service}.{method}({json.dumps(request, ensure_ascii=True, allow_nan=False, separators=(",", ":"))})\r\n'.encode('ascii')
        return self._exchange(command, timeout)

    def discover(self, timeout=None):
        duration = self.config.timeout_seconds if timeout is None else min(self.config.timeout_seconds, timeout)
        deadline = time.monotonic() + duration
        def command(value):
            remaining = deadline-time.monotonic()
            if remaining <= 0: raise SourceError('source_timeout', 'Provider discovery timed out')
            return self._exchange(value, timeout=remaining).decode('utf-8')
        listing = command(b'ls\r\n')
        services = {}
        for service in sorted(METHODS):
            if service not in listing.split():
                continue
            raw = command(('ls -l ' + service + '\r\n').encode('ascii'))
            services[service] = dict(re.findall(
                r'com\.alibaba\.fastjson\.JSONObject\s+(\w+)\(([A-Za-z0-9_.$]+)\)', raw))
            if not services[service]:
                raise SourceError('source_protocol_error', 'Advertised service has no readable typed query signatures')
        return services

    def _exchange(self, command, timeout=None):
        from data_gateway.execution_budget import remaining_timeout
        duration = remaining_timeout(min(self.config.timeout_seconds, timeout) if timeout is not None else self.config.timeout_seconds)
        deadline = time.monotonic() + duration
        received = bytearray()
        began=time.monotonic();phase='connect';connected=False;sent=False
        def diagnostics():
            return {'stage':'source_'+phase,'transport_phase':phase,'connection_established':connected,'request_sent':sent,
                    'remote_execution_possible':sent is not False,'remote_cancellation_confirmed':False,
                    'source_accessed':False if not connected else True if sent is True else None,
                    'source_outcome':'not_attempted' if sent is False else 'unknown',
                    'elapsed_ms':round((time.monotonic()-began)*1000,1),'timeout_seconds':duration,
                    'bytes_received':len(received),'source_endpoint':str(self.config.host)+':'+str(self.config.port)}
        try:
            with socket.create_connection((self.config.host, self.config.port), timeout=duration) as stream:
                connected=True;phase='send';sent=None
                stream.settimeout(max(0.001, deadline - time.monotonic()))
                stream.sendall(command)
                sent=True;phase='receive'
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError()
                    stream.settimeout(remaining)
                    chunk = stream.recv(32768)
                    if not chunk:
                        raise SourceError('source_protocol_error', 'Connection closed before response completed')
                    received.extend(chunk)
                    if len(received) > self.config.max_response_bytes:
                        raise SourceError('source_response_limit', 'Source response too large; reduce chunk size')
                    prompt = PROMPT.search(received)
                    if prompt:
                        if not received[:prompt.start()].strip():
                            received.clear()
                        else:
                            return bytes(received)
        except SourceError as error:
            for key,value in diagnostics().items():error.scope.setdefault(key,value)
            raise
        except TimeoutError as error:
            message='Provider connection timed out before the request was sent' if phase=='connect' else 'Provider response timed out; remote execution outcome is unknown' if phase=='receive' else 'Provider send timed out; partial transmission is possible'
            raise SourceError('source_timeout',message,**diagnostics()) from error
        except OSError as error:
            message='Cannot connect to configured provider; no request was sent' if phase=='connect' else 'Provider connection failed after connection establishment; inspect request_sent and remote execution uncertainty'
            raise SourceError('source_connection_error',message,**diagnostics()) from error


class MeasurementHistoryService:
    def __init__(self, config, transport=None):
        self.config = config
        self.transport = transport or DubboDiagnosticTransport(config)

    def query_series(self, dataset, start, end, timeout=None):
        if self.config.mode != 'dubbo_diagnostic':
            raise SourceError('source_not_connected', 'Measurement source is disabled')
        if dataset.method not in METHODS.get(dataset.service, set()):
            raise SourceError('method_not_supported', 'Configured measurement method is not registered')
        if dataset.data_type in {10, 11} and (dataset.method != 'GenericConMeasure' or dataset.step_minutes not in {15, 60}):
            raise SourceError('statistic_not_supported', 'Energy mode requires verified GenericConMeasure 15/60 minute mapping')
        if dataset.data_type == 2 and dataset.method != 'PwrgridConMeasure':
            raise SourceError('method_not_supported', 'Backup data is supported only for grid measurement')
        device = {'sgDevId': dataset.object_id}
        if dataset.station_id is not None:
            device['sgStId'] = dataset.station_id
        request = {'class': 'dcloud.bigdata.measure.MeasDataRequest', 'ids': [device],
                   'measType': dataset.measurement_id, 'dataSourceId': dataset.source_id,
                   'startTime': int(start.timestamp() * 1000), 'endTime': int(end.timestamp() * 1000) - 1,
                   'interval': dataset.interval_minutes, 'timeSpace': dataset.step_minutes, 'dataType': dataset.data_type}
        try:
            mapping = parse_payload(self.transport.invoke(dataset.service, dataset.method, request, timeout=timeout))
            points = []
            seen = False
            for key, values in mapping.items():
                obj = json.loads(key)
                if not isinstance(obj, dict) or obj.get('sgDevId') != dataset.object_id:
                    raise SourceError('source_protocol_error', 'Source returned an unexpected object')
                if 'sgStId' in obj and (obj.get('sgStId') or '') != (dataset.station_id or ''):
                    raise SourceError('source_protocol_error', 'Source returned an unexpected station')
                if seen:
                    raise SourceError('source_protocol_error', 'Source returned a duplicate object')
                seen = True
                if not isinstance(values, list):
                    raise SourceError('source_protocol_error', 'Measurement points must be a list')
                for row in values:
                    if type(row.get('isNull')) is not int or row['isNull'] not in {0, 1}:
                        raise SourceError('source_protocol_error', 'Invalid isNull flag')
                    value = row.get('value') if row['isNull'] == 1 else None
                    if row['isNull'] == 1 and (type(value) not in {float, int} or not math.isfinite(value)):
                        raise SourceError('source_protocol_error', 'Invalid measurement value')
                    raw_time = row['time']
                    stamp = datetime.fromtimestamp(raw_time / 1000, CHINA) if type(raw_time) in {int, float} else parse_time(raw_time if '+' in raw_time or raw_time.endswith('Z') else raw_time + '+08:00')
                    if start <= stamp < end:
                        points.append({'time': stamp.isoformat(), 'value': value, 'valid': row['isNull'] == 1,
                                       'problem_type': row.get('problemType', row.get('problem_type')),
                                       'collect_time': row.get('collectTime')})
            return points
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
            raise SourceError('source_protocol_error', 'Invalid measurement result schema') from error
