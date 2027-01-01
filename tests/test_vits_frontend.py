"""Synthetic frontend tests; no participant recordings or model weights."""
import copy
import json

import pytest

from tunemoves.integrations import vits_frontend as vits
from tunemoves.integrations.gobshite_annotations import digest
from tunemoves.integrations.gobshite_batch import prepare_research_batch
from test_gobshite_corpus import exported
from test_gobshite_dataset import add, live, plan


def test_text_roundtrip_preserves_regional_spelling_and_unicode():
    for text in ("Ey up, lad!", "Wha’ gwan?", "ɜː e\u0301 café", "  Now then.  "):
        ids = vits.encode_text(text)
        assert ids[0] == 1 and ids[-1] == 2 and 0 not in ids
        assert all(0 <= x < vits.VOCAB_SIZE for x in ids)
        assert vits.decode_text(ids) == text
    assert vits.encode_text("é") != vits.encode_text("e\u0301")


@pytest.mark.parametrize("text", ["", "   ", "a\0b", "\ud800", "x"*511])
def test_invalid_text_rejected_without_truncation(text):
    with pytest.raises(ValueError):
        vits.encode_text(text)


@pytest.mark.parametrize("ids", [(1,0,2),(1,259,2),(True,4,2),(1,258,2)])
def test_invalid_token_sequences_rejected(ids):
    with pytest.raises(ValueError):
        vits.decode_text(ids)


def dataset(exported, *, short=False, text=None):
    root, manifest, _ = exported
    template = manifest["entries"][0]
    entries = []
    for i in range(6):
        t = copy.deepcopy(template)
        frames = 4000 if short else 24000+i*1000
        t["audio"]["frames"] = frames
        t["record"]["source"]["end"] = 12500+frames
        t["record"]["candidate"]["end"] = 12500+frames
        if text is not None:
            t["review"]["transcript"] = text
        entries.append(add(root,t,i+1,legacy=True))
    manifest["entries"] = entries
    p = plan(root, manifest)
    keys = [r["clip_id"] for r in p["entries"] if r["split"] == "train"][:2]
    return root,p,keys


def prepare(root,p,keys,**kwargs):
    return vits.prepare_vits_inputs(root,plan=p,plan_sha256=digest(p),
        split="train",clip_ids=keys,revalidate=kwargs.pop("revalidate",live),**kwargs)


def test_cpu_tensor_geometry_and_exact_padding(exported):
    torch = pytest.importorskip("torch")
    root,p,keys = dataset(exported)
    checks = []
    def checked(*a,**kw):
        checks.append(1)
        return live(*a,**kw)
    result = prepare(root,p,keys,revalidate=checked)
    assert len(checks) == 3
    assert result.training_authorized is False
    receipt = json.loads(result.receipt_json)
    assert receipt["profile_sha256"] == digest(vits.profile())
    assert receipt["training_authorized"] is False
    assert receipt["split"] == "train"
    assert "corrected text" not in repr(result) and "corrected text" not in result.receipt_json.decode()
    assert result.spectra.shape[:2] == (2,513)
    assert result.waveforms.shape[:2] == (2,1)
    assert result.spectra.dtype == result.waveforms.dtype == torch.float32
    assert result.text_ids.dtype == torch.int64
    assert result.spectra.device.type == "cpu"
    assert not result.spectra.requires_grad
    assert bool(torch.isfinite(result.spectra).all())
    assert result.waveform_lengths.tolist() == sorted(result.waveform_lengths.tolist(),reverse=True)
    for i,e in enumerate(receipt["entries"]):
        n,k,t = (e[name] for name in ("waveform_frames","spectrum_frames","text_tokens"))
        assert k == n//256
        assert vits.decode_text(tuple(result.text_ids[i,:t].tolist())) == "corrected text"
        assert torch.count_nonzero(result.waveforms[i,:,n:]).item() == 0
        assert torch.count_nonzero(result.spectra[i,:,k:]).item() == 0
        assert torch.count_nonzero(result.text_ids[i,t:]).item() == 0
    again = prepare(root,p,list(reversed(keys)))
    assert result.receipt_json == again.receipt_json
    assert torch.equal(result.spectra,again.spectra)
    assert torch.equal(result.waveforms,again.waveforms)


@pytest.mark.parametrize("short,text", [(True,None),(False,"x"*200)])
def test_no_infeasible_alignment_or_short_segment(exported,short,text):
    pytest.importorskip("torch")
    root,p,keys = dataset(exported,short=short,text=text)
    with pytest.raises(ValueError):
        prepare(root,p,keys)


def test_final_live_check_failure_returns_no_tensors(exported):
    pytest.importorskip("torch")
    root,p,keys = dataset(exported)
    calls=[]
    def denied(*a,**kw):
        calls.append(1)
        if len(calls)==3:
            raise PermissionError("revoked")
        return live(*a,**kw)
    with pytest.raises(PermissionError):
        prepare(root,p,keys,revalidate=denied)
    assert len(calls)==3


def test_frontend_requires_at_most_two_inputs(exported):
    root,p,keys = dataset(exported)
    keys.append(next(r["clip_id"] for r in p["entries"] if r["split"]=="train" and r["clip_id"] not in keys))
    with pytest.raises(ValueError):
        prepare(root,p,keys)


def test_collate_rejects_changed_pcm(exported):
    pytest.importorskip("torch")
    from dataclasses import replace
    root,p,keys = dataset(exported)
    batch = prepare_research_batch(root,plan=p,plan_sha256=digest(p),split="train",
        clip_ids=keys,revalidate=live,sample_rate=vits.SAMPLE_RATE,channels=1)
    changed = replace(batch.examples[0],pcm=bytes(len(batch.examples[0].pcm)))
    with pytest.raises(ValueError):
        vits._collate(replace(batch,examples=(changed,*batch.examples[1:])),lambda _:None)
