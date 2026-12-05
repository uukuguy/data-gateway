"""Atomic, mode-safe file writes and exclusive advisory file locks."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
from uuid import uuid4


def sync_directory(path):
    """Flush directory entry updates on POSIX filesystems."""
    if os.name == 'nt':
        return
    descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


@contextmanager
def file_lock(lock_path):
    """Acquire an exclusive advisory lock with owner-only file permissions."""
    target = Path(lock_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(target, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def atomic_write_text(path, text, *, mode=0o600, sync_parent=False):
    """Write text to a unique 0o600 temp file, fsync, and atomically replace target."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f'.{target.name}.{uuid4().hex}.tmp')
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
        if sync_parent:
            sync_directory(target.parent)
    finally:
        temporary.unlink(missing_ok=True)


def atomic_write_json(path, payload, *, mode=0o600, indent=None, trailing_newline=False, sync_parent=False):
    """Serialize JSON cleanly (no NaN/Inf) and write atomically."""
    rendered = json.dumps(payload, ensure_ascii=False, indent=indent, allow_nan=False)
    if trailing_newline:
        rendered += '\n'
    atomic_write_text(path, rendered, mode=mode, sync_parent=sync_parent)


def write_exclusive_json(path, payload, *, mode=0o600, indent=2, trailing_newline=True, sync_parent=False):
    """Create a new JSON file exclusively with restricted mode (raises FileExistsError if present)."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    rendered = json.dumps(payload, ensure_ascii=False, indent=indent, allow_nan=False)
    if trailing_newline:
        rendered += '\n'
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, 'w', encoding='utf-8') as handle:
        handle.write(rendered)
        handle.flush()
        os.fsync(handle.fileno())
    if sync_parent:
        sync_directory(target.parent)
