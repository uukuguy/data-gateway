"""Local recomputation must never certify evidence spanning SQLite updates."""

from contextlib import closing
import os
import sqlite3

import pytest

from scripts.capstone_sqlite_evidence import _revision, watch_copy, watch_sqlite


@pytest.fixture
def files(tmp_path):
    paths = [tmp_path / name for name in ("metadata.sqlite", "data.sqlite")]
    for path in paths:
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.executescript(
                "CREATE TABLE sample(v INTEGER); INSERT INTO sample VALUES(1)"
            )
    return paths


def update(path):
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute("UPDATE sample SET v=2")


def test_first_native_result_must_match_local_recomputation(files):
    with pytest.raises(ValueError, match="revision changed"):
        with watch_sqlite("fixture", *files) as evidence:
            evidence.observe({"source_revision": _revision("other", files)})


@pytest.mark.parametrize("index", [0, 1])
def test_independent_commit_detected_even_with_original_file_attributes(files, index):
    path = files[index]
    before = path.stat()
    original = _revision("fixture", files)
    with pytest.raises(ValueError, match="commit during"):
        with watch_copy("fixture", path.parent) as evidence:
            evidence.observe({"source_revision": original})
            update(path)
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
            assert _revision("fixture", files) == original
            evidence.check()


@pytest.mark.parametrize("index", [0, 1])
def test_wal_update_after_final_page_blocks_receipt(files, index):
    with closing(sqlite3.connect(files[index], isolation_level=None)) as db:
        db.executescript("PRAGMA journal_mode=WAL; PRAGMA wal_autocheckpoint=0;")
        with pytest.raises(ValueError, match="revision changed"):
            with watch_sqlite("fixture", *files) as evidence:
                evidence.check()
                db.execute("UPDATE sample SET v=2")


def test_replaced_database_invalidates_open_reader(files):
    with pytest.raises(ValueError, match="revision changed"):
        with watch_sqlite("fixture", *files) as evidence:
            replacement = files[1].with_suffix(".new")
            replacement.write_bytes(files[1].read_bytes())
            replacement.replace(files[1])
            evidence.check()


def test_missing_file_is_not_recreated(files):
    files[0].unlink()
    with pytest.raises(sqlite3.OperationalError):
        with watch_sqlite("fixture", *files):
            pytest.fail("should not open a missing source")
    assert not files[0].exists()


def test_rejected_sample_cannot_be_swallowed_to_certify_run(files):
    with pytest.raises(ValueError, match="restart"):
        with watch_sqlite("fixture", *files) as evidence:
            with pytest.raises(ValueError, match="revision changed"):
                evidence.observe({"source_revision": _revision("fixture", files[:1])})
