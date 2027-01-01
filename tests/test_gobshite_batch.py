"""Synthetic batches; no participant recordings or real rights grants."""
import json

import pytest

from tunemoves.integrations.gobshite_annotations import digest
from tunemoves.integrations.gobshite_batch import prepare_research_batch
from tunemoves.integrations.gobshite_preparation import prepare_research_example
from test_gobshite_corpus import exported, sha
from test_gobshite_dataset import fixture, live, plan


def setup(exported, n=6):
    root, manifest, _ = fixture(exported, n)
    p = plan(root, manifest)
    keys = [r["clip_id"] for r in p["entries"] if r["split"] == "train"]
    return root, p, keys


def batch(root, p, keys, **kwargs):
    return prepare_research_batch(root, plan=p, plan_sha256=kwargs.pop("plan_sha256", digest(p)),
                                  split=kwargs.pop("split", "train"), clip_ids=keys,
                                  sample_rate=kwargs.pop("sample_rate", 24000),
                                  revalidate=kwargs.pop("revalidate", live), **kwargs)


def test_two_full_checks_and_single_example_parity(exported):
    root, p, keys = setup(exported)
    calls, phases = [], []

    def checked(*args, **kwargs):
        calls.append(1)
        return live(*args, **kwargs)

    result = batch(root, p, keys, revalidate=checked, progress=phases.append)
    assert len(calls) == 2
    assert result == batch(root, p, list(reversed(keys)))
    manifest = json.loads(result.manifest_json)
    assert sha(result.manifest_json) == result.manifest_sha256
    assert manifest["source_manifest_sha256"] == p["manifest_sha256"]
    assert manifest["plan_sha256"] == digest(p)
    assert manifest["clips"] == len(keys) == 4
    assert manifest["frames"] == 8000
    assert result.training_authorized is manifest["training_authorized"] is False
    assert manifest["live_revalidation_required"] is True
    for k, example, ref in zip(sorted(keys), result.examples, manifest["entries"], strict=True):
        expected = prepare_research_example(root, plan=p, plan_sha256=digest(p),
            clip_id=k, revalidate=live, sample_rate=24000)
        assert example == expected
        assert ref["clip_id"] == k and ref["receipt_sha256"] == sha(example.receipt_json)
        assert ref["pcm_sha256"] == sha(example.pcm)
    assert "corrected text" not in repr(result)
    for private in ("corrected text", "private-speaker", "private-session", ".wav"):
        assert private not in result.manifest_json.decode()
    assert phases[-2:] == ["Revalidating complete corpus after batch preparation",
                           "Research batch prepared; training not authorized"]


@pytest.mark.parametrize("change", ["duplicate", "empty", "unknown", "mixed", "pin", "repinned-split", "channels", "rate"])
def test_invalid_batch_requests(exported, change):
    root, p, keys = setup(exported)
    args = {}
    if change == "duplicate": keys = [keys[0], keys[0]]
    elif change == "empty": keys = []
    elif change == "unknown": keys = ["0"*64]
    elif change == "mixed": keys.append(next(r["clip_id"] for r in p["entries"] if r["split"] == "test"))
    elif change == "pin": args["plan_sha256"] = "0"*64
    elif change == "repinned-split": p["entries"][0]["split"] = "unassigned"
    elif change == "channels": args["channels"] = 2
    else: args["sample_rate"] = 96000
    with pytest.raises(ValueError):
        batch(root, p, keys, **args)


@pytest.mark.parametrize("failure", ["initial", "final", "wav", "manifest"])
def test_batch_failure_never_returns_partial_examples(exported, failure):
    root, p, keys = setup(exported)
    calls, phases = [], []

    def checked(*args, **kwargs):
        calls.append(1)
        if failure == "initial" or (failure == "final" and len(calls) == 2):
            raise PermissionError("revoked")
        result = live(*args, **kwargs)
        if failure == "wav" and len(calls) == 1:
            (root / (keys[-1] + ".wav")).write_bytes(b"invalid")
        if failure == "manifest" and len(calls) == 2:
            (root / "manifest.json").write_bytes(b"{}")
        return result

    with pytest.raises((ValueError, PermissionError)):
        batch(root, p, keys, revalidate=checked, progress=phases.append)
    assert "Research batch prepared; training not authorized" not in phases
    assert len(calls) == (1 if failure in ("initial", "wav") else 2)


@pytest.mark.parametrize("limit", ["MAX_CLIPS", "MAX_BATCH_BYTES", "MAX_BATCH_FILTER_PRODUCTS"])
def test_budget_limits(exported, monkeypatch, limit):
    import tunemoves.integrations.gobshite_batch as module
    root, p, keys = setup(exported)
    monkeypatch.setattr(module, limit, 1)
    with pytest.raises(ValueError):
        batch(root, p, keys)


def test_insufficient_components_never_prepared(exported):
    root, p, _ = setup(exported, 2)
    with pytest.raises(ValueError):
        batch(root, p, [p["entries"][0]["clip_id"]])
