"""Result, request budget and metadata lifecycle shared only inside this service."""
from datetime import datetime, timezone
from functools import wraps
from hashlib import sha256
from inspect import Parameter, signature
import json
import logging
import threading
import time
from typing import Annotated, Literal
from typing_extensions import TypedDict
from pydantic import Field
from .config import DataEnvironment, KnownEnvironment, create_backend
from .errors import SourceError, ArgumentRejection
from .execution_budget import request_budget, checkpoint

ExpectedEnvironment = Annotated[KnownEnvironment | None, Field(
    description='Require this declared source environment before reading. A mismatch or undeclared environment stops the call. Omit for unconstrained reads.'
)]


ExpectedRevision = Annotated[str | None, Field(
    description='Copy data.source_revision from the first read of the same source to guard later calls. '
                'Restart evidence collection on mismatch. An unverifiable revision stops the call.'
)]
ExpectedSource = Annotated[str | None, Field(
    description='Require source_sha256 from the reviewed source receipt before access. SHA-256 of the ASCII-escaped JSON string for source_instance, lowercase hex.'
)]
ExpectedService = Annotated[str | None, Field(
    description='Require service_sha256 from the reviewed source receipt before access. SHA-256 of the ASCII-escaped JSON string for service_instance, lowercase hex.'
)]


_REQUIRED_GUARDS = {
    'expected_data_environment': Annotated[KnownEnvironment, Field(
        description='Required environment from the reviewed target. Verify against describe_service before reading.')],
    'expected_source_sha256': Annotated[str, Field(pattern=r'^[0-9a-f]{64}$',
        description='Required source fingerprint from the reviewed read_constraints.')],
    'expected_service_sha256': Annotated[str, Field(pattern=r'^[0-9a-f]{64}$',
        description='Required service fingerprint from the reviewed read_constraints.')],
}


def guarded_signature(method, *, read_constraints, query_ref):
    """Give only this instance's MCP wrapper a strict, non-null input contract."""
    sig = signature(method)
    params = dict(sig.parameters)
    required = dict(_REQUIRED_GUARDS) if read_constraints else {}
    if query_ref:
        required["expected_query_ref"] = Annotated[str, Field(
            min_length=1, description="Required nonblank query_ref from prepare_data_query for the same request."
        )]
    for key, annotation in required.items():
        params[key] = params[key].replace(annotation=annotation, default=Parameter.empty)
    return sig.replace(parameters=params.values())


def _fingerprint(value):
    return sha256(json.dumps(value).encode()).hexdigest()


class Provenance(TypedDict):
    source_instance: str
    service_instance: str
    data_environment: DataEnvironment
    driver: str
    read_at: str
    transaction_snapshot_verified: bool

class Result(TypedDict):
    status: Literal['ok','error']
    data: dict
    provenance: Provenance
    error: dict | None


def operation(function):
    @wraps(function)
    def invoke(self, *args, **kwargs):
        started = time.monotonic()
        data, error = {}, None
        # Serialized per service process: avoid races in the driver metadata caches.
        # Queueing is bounded and does not leave an abandoned database thread.
        acquired = False
        try:
            if self.settings.require_read_constraints and function.__name__ != 'describe_service':
                missing = [key for key in _REQUIRED_GUARDS if kwargs.get(key) is None]
                if missing:
                    raise SourceError('read_constraints_required',
                                      'Check describe_service against the reviewed target and supply all read_constraints.',
                                      executed=False, source_accessed=False, missing=missing)
            expected = kwargs.pop('expected_data_environment', None)
            actual = self.settings.data_environment
            if expected is not None and (actual == 'unknown' or expected != actual):
                reason = 'data_environment_unknown' if actual == 'unknown' else 'data_environment_mismatch'
                raise SourceError(reason, 'Required data environment unavailable; rediscover a matching source',
                                  executed=False, source_accessed=False, actual=actual)
            for field, value in (('source', self.backend.source_id), ('service', self.settings.instance_id)):
                required = kwargs.pop('expected_' + field + '_sha256', None)
                if required is not None and required != _fingerprint(value):
                    raise SourceError(field + '_instance_mismatch', 'Required identity changed. Review the source before retrying.',
                                      executed=False, source_accessed=False)
            acquired = self.lock.acquire(timeout=self.settings.request_timeout_seconds)
            if not acquired:
                raise SourceError('service_busy', 'Request queue budget exhausted; retry later', executed=False)
            remaining = self.settings.request_timeout_seconds - (time.monotonic()-started)
            if remaining <= 0:
                raise SourceError('query_timeout', 'Request budget exhausted before source access', executed=False)
            with request_budget(remaining):
                if time.monotonic() - self.metadata_read_at > self.settings.metadata_ttl_seconds:
                    self.backend._tables = None
                    self.backend._descriptions.clear()
                    self.metadata_read_at = time.monotonic()
                driver = self.backend.driver
                directory_read = function.__name__ in {'search_data_catalog', 'describe_data_table'}
                track = directory_read and driver.name == 'sqlite'
                if directory_read:
                    expected_revision = kwargs.pop('expected_source_revision', None)
                    if track or expected_revision is not None:
                        identity = self.backend.read_identity(expected_revision)
                data = function(self, *args, **kwargs)
                if track:
                    if driver.cache_identity() != identity:
                        raise SourceError('source_changed', 'Source changed during directory read; restart evidence collection')
                    data = {**data, 'source_revision': driver.source_revision(self.backend.source_id, identity)}
                checkpoint()
                if len(json.dumps(data, ensure_ascii=False, default=str).encode()) > 2_000_000:
                    raise SourceError('source_response_limit','Response exceeds 2 MB; reduce page size or projection')
        except SourceError as exc:
            error={'reason':exc.reason, 'message':str(exc), 'scope':exc.scope}
        except (ValueError, TypeError, KeyError) as exc:
            error={'reason':'invalid_request','message':str(exc),'scope':getattr(exc,'scope',{'executed':False})}
        except Exception:
            logging.exception('Source call failed: %s', function.__name__)
            error={'reason':'source_error','message':'Source access failed; inspect the private service log','scope':{}}
        finally:
            if acquired: self.lock.release()
        logging.info('tool=%s status=%s duration_ms=%.1f',function.__name__,'error' if error else 'ok',(time.monotonic()-started)*1000)
        return {'status':'error' if error else 'ok','data':{} if error else data,'error':error,
            'provenance':{'source_instance':self.backend.source_id, 'service_instance':self.settings.instance_id,
                'data_environment':self.settings.data_environment,
                'driver':self.backend.driver.name, 'read_at':datetime.now(timezone.utc).isoformat(),
                'transaction_snapshot_verified':False}}
    return invoke

class BaseService:
    def __init__(self, config):
        self.settings, self.backend = create_backend(config)
        self.lock = threading.RLock()
        self.metadata_read_at = 0.

    @operation
    def describe_service(self) -> Result:
        """Describe identity, environment and limits without reading records. After checking the intended target, copy data.read_constraints into top-level arguments for each business call to this service. Stop if null or inconsistent with the reviewed target. Coverage and freshness require separate evidence."""
        constraints = None
        if self.settings.data_environment != 'unknown':
            constraints = {
                'expected_data_environment': self.settings.data_environment,
                'expected_source_sha256': _fingerprint(self.backend.source_id),
                'expected_service_sha256': _fingerprint(self.settings.instance_id),
            }
        return {'service':self.service_name, 'version':'0.1.2', 'tools':list(self.tools),
            'source_instance':self.backend.source_id, 'service_instance':self.settings.instance_id,
            'data_environment':self.settings.data_environment,
            'source_revision_mode': 'sqlite-v1' if self.backend.driver.name == 'sqlite' else 'unavailable',
            'require_read_constraints': self.settings.require_read_constraints,
            'read_constraints': constraints, 'require_query_ref': self.settings.require_query_ref,
            'environment_basis':'not_declared' if self.settings.data_environment == 'unknown' else 'service_configuration',
            'coverage_verified':False, 'freshness_verified':False,
            'read_only_api':True, 'raw_sql':False, 'max_rows':1000, 'max_response_bytes':2000000,
            'statement_timeout_seconds':self.settings.timeout_seconds,
            'request_timeout_seconds':self.settings.request_timeout_seconds,
            'metadata_ttl_seconds':self.settings.metadata_ttl_seconds,
            'whole_directory_export':False, 'aggregate_cache':False,
            'limitations':['No shared transactional snapshot with other services',
                'Directory existence does not establish measurement coverage',
                'Same underlying source is not independent corroborating evidence']}
