"""Deterministic, bounded, half-open query planning in the source time zone."""
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone as dt_timezone
import hashlib
import json
from zoneinfo import ZoneInfo


def aware(value):
    result = datetime.fromisoformat(value)
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError('An explicit UTC offset is required')
    return result


def positive(value, name):
    if type(value) is not int or value <= 0:
        raise ValueError(f'{name} must be a positive integer')
    return value


@dataclass(frozen=True)
class Shard:
    index: int
    start: str
    end: str


@dataclass(frozen=True)
class QueryPlan:
    source_fingerprint: str
    timezone: str
    query_json: str
    shards: tuple[Shard, ...]
    fingerprint: str

    def document(self):
        return asdict(self)

    @classmethod
    def restore(cls, document):
        data = dict(document)
        data['shards'] = tuple(Shard(**item) for item in data['shards'])
        return cls(**data)


def plan_query(source_fingerprint, start, end, max_window_seconds, timezone, query):
    if not isinstance(source_fingerprint, str) or not source_fingerprint.strip():
        raise ValueError('An explicit source fingerprint is required')
    positive(max_window_seconds, 'max_window_seconds')
    if not isinstance(query, dict):
        raise ValueError('query must be an object')
    query_json = json.dumps(query, sort_keys=True, separators=(',', ':'), allow_nan=False)
    zone = ZoneInfo(timezone)
    first, last = aware(start).astimezone(zone), aware(end).astimezone(zone)
    if first.astimezone(dt_timezone.utc) >= last.astimezone(dt_timezone.utc):
        raise ValueError('The requested range must have start before end')
    cursor = first
    shards = []
    while cursor.astimezone(dt_timezone.utc) < last.astimezone(dt_timezone.utc):
        # Window length is elapsed time, including zones with daylight-saving changes.
        window_end = (cursor.astimezone(dt_timezone.utc) + timedelta(seconds=max_window_seconds)).astimezone(zone)
        year_end = datetime(cursor.year + 1, 1, 1, tzinfo=zone)
        boundary = min(last, window_end, year_end, key=lambda d: d.astimezone(dt_timezone.utc))
        shards.append(Shard(len(shards), cursor.isoformat(), boundary.isoformat()))
        if len(shards) > 100_000:
            raise ValueError('Plan exceeds 100000 shards; choose a larger source window')
        cursor = boundary
    identity = {'format': 1, 'source': source_fingerprint, 'timezone': timezone,
                'query': query_json, 'shards': [asdict(s) for s in shards]}
    fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    return QueryPlan(source_fingerprint, timezone, query_json, tuple(shards), fingerprint)
