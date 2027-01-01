"""Synthetic private cache, never actual participant recordings."""
import json
import os
import sqlite3

import pytest

from tunemoves.integrations import gobshite_cache as cache
from tunemoves.integrations import gobshite_preparation as preparation
from test_gobshite_batch import setup, batch
from test_gobshite_corpus import exported
from test_gobshite_dataset import live


@pytest.fixture
def private(tmp_path_factory):
    directory = tmp_path_factory.mktemp("private-cache").resolve()
    directory.chmod(0o700)
    return directory


def cached(root, plan, keys, private, **kwargs):
    return batch(root, plan, keys, cache_directory=private,
                 retention_seconds=kwargs.pop("retention_seconds", 600), **kwargs)


def rows(private):
    with sqlite3.connect(private / cache.FILE) as db:
        return db.execute("SELECT kind,key,source,created,expires,sha256,payload FROM items ORDER BY kind,key").fetchall()


def test_cache_reuses_overlapping_batches_and_preserves_receipts(exported, private, monkeypatch):
    root, plan, keys = setup(exported)
    first = cached(root, plan, keys[:3], private)
    calls = []
    original = preparation._convert

    def convert(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(preparation, "_convert", convert)
    checks, phases = [], []

    def checked(*args, **kwargs):
        checks.append(1)
        return live(*args, **kwargs)

    second = cached(root, plan, keys[1:], private, revalidate=checked, progress=phases.append)
    assert len(calls) == 1 and len(checks) == 2
    assert sum(p == "Reusing verified private PCM derivative" for p in phases) == 2
    assert second == batch(root, plan, keys[1:])
    saved = rows(private)
    assert sum(r[0] == "pcm" for r in saved) == 4
    assert sum(r[0] == "manifest" for r in saved) == 2
    assert cache.read_cached_batch_manifest(private, manifest_sha256=first.manifest_sha256) == first.manifest_json
    assert cache.read_cached_batch_manifest(private, manifest_sha256=second.manifest_sha256) == second.manifest_json
    assert all(r[2] == plan["manifest_sha256"] for r in saved)
    for r in saved:
        assert b"corrected text" not in r[-1] and b"private-speaker" not in r[-1]
    assert json.loads(second.manifest_json)["training_authorized"] is False


def test_expiry_no_extension_and_shorter_retention(exported, private, monkeypatch):
    root, plan, keys = setup(exported)
    now = [1000]
    monkeypatch.setattr(cache, "_now", lambda: now[0])
    first = cached(root, plan, keys, private, retention_seconds=100)
    assert all(r[4] == 1100 for r in rows(private))
    now[0] = 1020
    assert first == cached(root, plan, keys, private, retention_seconds=40)
    assert all(r[3:5] == (1000, 1040) for r in rows(private))
    now[0] = 1040
    assert cache.read_cached_batch_manifest(private, manifest_sha256=first.manifest_sha256) is None
    assert cache.purge_research_cache(private, expired_only=True) == len(keys)+1
    assert not rows(private)


def test_different_rates_use_separate_derivatives(exported, private):
    root, plan, keys = setup(exported)
    cached(root, plan, keys[:1], private, sample_rate=24000)
    cached(root, plan, keys[:1], private, sample_rate=16000)
    assert sum(r[0] == "pcm" for r in rows(private)) == 2


@pytest.mark.parametrize("kind", ["pcm", "manifest"])
def test_corruption_rejected(exported, private, kind):
    root, plan, keys = setup(exported)
    result = cached(root, plan, keys, private)
    with sqlite3.connect(private / cache.FILE) as db:
        db.execute("UPDATE items SET payload=zeroblob(length(payload)) WHERE kind=?", (kind,))
    with pytest.raises(ValueError):
        cached(root, plan, keys, private)
    if kind == "manifest":
        with pytest.raises(ValueError):
            cache.read_cached_batch_manifest(private, manifest_sha256=result.manifest_sha256)


@pytest.mark.parametrize("when", [1, 2])
def test_revocation_never_returns_or_commits_new_batch(exported, private, when):
    root, plan, keys = setup(exported)
    cached(root, plan, keys[:1], private)
    before = rows(private)
    calls = []

    def denied(*args, **kwargs):
        calls.append(1)
        if len(calls) == when:
            raise PermissionError("revoked")
        return live(*args, **kwargs)

    with pytest.raises(PermissionError):
        cached(root, plan, keys, private, revalidate=denied)
    assert rows(private) == before
    assert cache.purge_research_cache(private, source_manifest_sha256=plan["manifest_sha256"]) == 2
    assert not rows(private)


def test_cache_hit_still_checks_native_audio(exported, private):
    root, plan, keys = setup(exported)
    cached(root, plan, keys, private)
    (root / (keys[0] + ".wav")).write_bytes(b"changed")
    with pytest.raises(ValueError):
        cached(root, plan, keys, private)


def test_cache_quota_evicts_and_is_bounded(exported, private, monkeypatch):
    root, plan, keys = setup(exported)
    monkeypatch.setattr(cache, "MAX_ITEMS", 2)
    monkeypatch.setattr(cache, "MAX_BYTES", 6500)
    cached(root, plan, keys, private)
    saved = rows(private)
    assert len(saved) <= 2 and sum(len(r[-1]) for r in saved) <= 6500


@pytest.mark.parametrize("retention", [0, True, cache.MAX_RETENTION+1])
def test_invalid_retention(exported, private, retention):
    root, plan, keys = setup(exported)
    with pytest.raises(ValueError):
        cached(root, plan, keys, private, retention_seconds=retention)


def test_private_cache_not_inside_export(exported):
    root, plan, keys = setup(exported)
    directory = root / "private-cache"
    directory.mkdir(mode=0o700)
    with pytest.raises(ValueError):
        cached(root, plan, keys, directory)
    assert not list(directory.iterdir())


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission check")
def test_shared_directory_rejected(exported, private):
    root, plan, keys = setup(exported)
    private.chmod(0o755)
    with pytest.raises(ValueError):
        cached(root, plan, keys, private)
    assert not list(private.iterdir())


def test_foreign_database_rejected(exported, private):
    root, plan, keys = setup(exported)
    path = private / cache.FILE
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA user_version=1")
        db.execute("CREATE TABLE important (data TEXT)")
    path.chmod(0o600)
    with pytest.raises(ValueError):
        cached(root, plan, keys, private)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT * FROM important").fetchall() == []


def test_retention_never_outlasts_bound_grant(exported, private, monkeypatch):
    from datetime import datetime
    root, plan, keys = setup(exported)
    expiry = int(datetime.fromisoformat("2099-01-01T00:00:00+00:00").timestamp())
    now = [expiry-10]
    monkeypatch.setattr(cache, "_now", lambda: now[0])
    result = cached(root, plan, keys, private, retention_seconds=600)
    assert all(r[4] == expiry for r in rows(private))
    now[0] = expiry
    assert cache.read_cached_batch_manifest(private, manifest_sha256=result.manifest_sha256) is None
    assert cache.purge_research_cache(private, expired_only=True) == len(keys)+1
    with pytest.raises(ValueError):
        cached(root, plan, keys, private, retention_seconds=600)
    assert not rows(private)
