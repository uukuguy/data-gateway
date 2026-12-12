"""Separate durable definitions and immutable validations from expiring references."""
from hashlib import sha256
import json
from time import time
from uuid import NAMESPACE_URL, UUID, uuid5

from .atomic_files import atomic_write_json, file_lock

_SAMPLE_FIELDS = {"name", "sample_window", "sample_parameters", "validation", "validated_at"}


def _key(payload):
    return uuid5(NAMESPACE_URL, json.dumps(payload, sort_keys=True, ensure_ascii=False)).hex


def _check(ref):
    if not isinstance(ref, str) or UUID(ref).hex != ref:
        raise ValueError("Invalid slice view reference")


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _event_id(definition):
    return sha256(json.dumps(definition, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class SliceViews:
    """The root document is an atomic pointer. Legacy inline definitions remain readable."""

    def __init__(self, directory):
        self.directory = directory
        self._catalog = {}

    def _event(self, ref, definition):
        event = _event_id(definition)
        path = self.directory / "events" / ref / (event + ".json")
        if not path.exists():
            atomic_write_json(path, definition, sync_parent=True)
        elif _event_id(_read(path)) != event:
            raise ValueError("Validation digest mismatch")
        return event

    def save(self, definition, *, invalidations=None):
        identity = {k: v for k, v in definition.items() if k not in _SAMPLE_FIELDS}
        ref = _key(identity)
        path = self.directory / f"{ref}.json"
        with file_lock(self.directory / ".lock"):
            if definition.get("validation"):
                previous = self.load(ref) if path.exists() else {}
                checked = definition["validation"].get("checked_at", 0)
                if checked < (previous.get("validation") or {}).get("checked_at", 0):
                    raise ValueError("该验证早于当前验证，请重新试读")
                marker = invalidations / ref if invalidations else None
                if marker and marker.exists() and checked <= marker.stat().st_mtime:
                    raise ValueError("该验证已失效，请重新试读")
                event = self._event(ref, definition)
                pointer = _read(path) if path.exists() else {}
                first = pointer.get("first_event")
                if not first and previous.get("validation"):
                    first = self._event(ref, previous)
                atomic_write_json(path, {"current_event": event, "first_event": first or event}, sync_parent=True)
                if marker:
                    marker.unlink(missing_ok=True)
            elif not path.exists():
                atomic_write_json(path, definition, sync_parent=True)
        return ref

    def invalidate(self, ref, definition, invalidations):
        with file_lock(self.directory / ".lock"):
            if self.load(ref) == definition:
                invalidations.mkdir(parents=True, exist_ok=True)
                (invalidations / ref).touch(mode=0o600)

    def load(self, ref, *, first=False):
        _check(ref)
        try:
            document = _read(self.directory / f"{ref}.json")
            if "current_event" not in document:
                return document
            event = document["first_event" if first else "current_event"]
            if len(event) != 64 or any(c not in "0123456789abcdef" for c in event):
                raise ValueError("Invalid validation reference")
            definition = _read(self.directory / "events" / ref / f"{event}.json")
            if _event_id(definition) != event:
                raise ValueError("Validation digest mismatch")
            return definition
        except FileNotFoundError:
            raise ValueError("Unknown slice view reference") from None

    def list(self):
        # Reuse unchanged records across summary rebuilds and dictionary lookups.
        # Atomic replacements change the inode even on coarse timestamp filesystems.
        from copy import deepcopy
        current = {}
        for path in sorted(self.directory.glob("*.json")):
            stat = path.stat()
            key = (path.stem, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns)
            definition = self._catalog.get(key)
            if definition is None:
                definition = self.load(path.stem)
            if len(current) < 4096:
                current[key] = definition
            yield path.stem, deepcopy(definition)
        self._catalog = current


class TemporarySlices:
    """Per-kind quota. Never evict live validation, plan or pagination references."""

    def __init__(self, directory, *, ttl=1800, max_files=4096, max_bytes=64 << 20):
        self.directory, self.ttl = directory, ttl
        self.max_files, self.max_bytes = max_files, max_bytes
        self.metrics = {"reclaimed_files": 0, "reclaimed_bytes": 0, "quota_rejections": 0}

    def _sweep(self, now, *, check_document=False):
        size = count = 0
        for path in self.directory.glob("*.json"):
            stat = path.stat()
            expiry = stat.st_mtime + self.ttl
            if check_document and expiry > now:
                try:
                    document = _read(path)
                    expiry = min(expiry, document.get("expires_at", expiry), document.get("expires", expiry))
                except (ValueError, TypeError, AttributeError, OSError):
                    # Never evict an unreadable reference before its file TTL.
                    pass
            if expiry <= now:
                path.unlink()
                self.metrics["reclaimed_files"] += 1
                self.metrics["reclaimed_bytes"] += stat.st_size
            else:
                count += 1
                size += stat.st_size
        self.metrics.update(live_files=count, live_bytes=size)
        return count, size

    def collect(self):
        with file_lock(self.directory / ".lock"):
            self._sweep(time(), check_document=True)
            return self.metrics.copy()

    def save(self, definition):
        ref = _key(definition)
        path = self.directory / f"{ref}.json"
        with file_lock(self.directory / ".lock"):
            incoming = len(json.dumps(definition, ensure_ascii=False).encode())
            # Parse live files only under pressure, since receipts may expire before TTL.
            for check_document in (False, True):
                count, size = self._sweep(time(), check_document=check_document)
                if path.exists():
                    size -= path.stat().st_size
                    count -= 1
                if count < self.max_files and size + incoming <= self.max_bytes:
                    break
            else:
                self.metrics["quota_rejections"] += 1
                raise ValueError("临时引用容量已满，请在已有引用到期后重新准备")
            atomic_write_json(path, definition)
        return ref

    def load(self, ref):
        _check(ref)
        path = self.directory / f"{ref}.json"
        with file_lock(self.directory / ".lock"):
            try:
                expiry = path.stat().st_mtime + self.ttl
                document = _read(path)
                if not isinstance(document, dict) or _key(document) != ref:
                    raise ValueError("临时引用与内容不一致，请重新准备")
                if time() < min(expiry, document.get("expires_at", expiry), document.get("expires", expiry)):
                    return document
                path.unlink()
            except FileNotFoundError:
                pass
        raise ValueError("临时引用已过期或不存在，请重新准备")
