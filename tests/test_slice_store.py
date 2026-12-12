import json
import os
from time import time

import pytest

from data_gateway.slice_store import SliceViews, TemporarySlices


def test_revalidation_atomic_history_and_stale_receipt(tmp_path):
    store = SliceViews(tmp_path)
    old = {"tool": "t", "validation": {"checked_at": 1}, "sample_parameters": {"k": "old"}}
    new = {**old, "validation": {"checked_at": 2}, "sample_parameters": {"k": "new"}}
    ref = store.save(old)
    # Migrate a definition from an older deployment.
    (tmp_path / f"{ref}.json").write_text(json.dumps(old))
    assert store.save(new) == ref
    with pytest.raises(ValueError):
        store.save(old)
    store.invalidate(ref, old, tmp_path / "invalid")
    assert not (tmp_path / "invalid" / ref).exists()
    reopened = SliceViews(tmp_path)
    assert reopened.load(ref, first=True) == old
    assert list(reopened.list()) == [(ref, new)]


def test_quota_protects_live_references_and_reclaims_expiry(tmp_path):
    store = TemporarySlices(tmp_path, ttl=100, max_files=1, max_bytes=100)
    ref = store.save({"active": 1})
    with pytest.raises(ValueError, match="容量"):
        store.save({"active": 2})
    assert store.load(ref) == {"active": 1}
    os.utime(tmp_path / f"{ref}.json", (time()-200, time()-200))
    assert store.collect()["reclaimed_files"] == 1
    store.save({"active": 2})
    with pytest.raises(ValueError, match="过期"):
        store.load(ref)
