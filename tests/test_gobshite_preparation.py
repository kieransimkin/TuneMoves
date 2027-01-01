"""Synthetic planned examples; never actual participant speech."""
import json
from math import pi, sin, sqrt
import struct
from types import SimpleNamespace

import pytest

from tunemoves.integrations.gobshite_annotations import digest
from tunemoves.integrations.gobshite_preparation import (
    _convert, _derived_annotations, frame_at, prepare_research_example,
)
from test_gobshite_corpus import exported, sha
from test_gobshite_dataset import fixture, live, plan


def prepare(root, p, key=None, **kwargs):
    return prepare_research_example(root, plan=p, plan_sha256=digest(p),
        clip_id=key or p["entries"][0]["clip_id"], revalidate=kwargs.pop("revalidate", live),
        sample_rate=kwargs.pop("sample_rate", 24000), **kwargs)


def test_exact_native_and_resampled_receipts(exported):
    root, manifest, _ = fixture(exported)
    p = plan(root, manifest)
    key = p["entries"][0]["clip_id"]
    native = prepare(root, p, key, sample_rate=48000)
    prepared = prepare(root, p, key)
    receipt = json.loads(prepared.receipt_json)
    assert native.frames == 4000 and prepared.frames == 2000
    assert sha(native.pcm) == receipt["native"]["pcm_sha256"]
    assert sha(prepared.pcm) == receipt["output"]["pcm_sha256"]
    assert receipt["preprocessing"]["resampler"] == "blackman-sinc-v1"
    assert prepared.final_transcript == "corrected text"
    assert receipt["split"] == p["entries"][0]["split"]
    assert receipt["plan_sha256"] == digest(p)
    assert receipt["native_annotations_sha256"] == sha(prepared.native_annotations_json)
    assert receipt["derived_annotations_sha256"] == sha(prepared.derived_annotations_json)
    assert prepared.training_authorized is receipt["training_authorized"] is False
    assert "corrected text" not in repr(prepared)
    assert prepare(root, p, key) == prepared
    native_view = json.loads(prepared.native_annotations_json)
    view = json.loads(prepared.derived_annotations_json)
    assert native_view["staged_words"][0]["start"] == 500
    assert view["staged_words"][0]["phones"] == [{"phone":"ə","start":250,"end":750}]
    assert view["final_transcript_matches"] is False and view["applies_to"] == "staged-transcript"
    assert view["phone_boundaries_independently_verified"] is False


def test_rounding_and_collapsed_boundaries():
    assert [frame_at(i, 48000, 24000) for i in range(5)] == [0,1,1,2,2]
    view = dict(sample_rate=48000, final_transcript_matches=True,
        staged_words=[dict(text="x",start=0,end=2,phones=[dict(phone="a",start=0,end=1),
                       dict(phone="b",start=1,end=2)])], acoustic_intervals=[])
    data = json.dumps(view).encode()
    derived, state = _derived_annotations(data,48000,24000,1)
    assert derived is None and state == "collapsed-boundary"
    assert _derived_annotations(None,48000,24000,1) == (None,"absent")


def test_native_stereo_downmix_and_identity():
    pcm = struct.pack("<hhhhhh", -32768,32767, 1,2, -1,-2)
    clip = SimpleNamespace(frames=3,sample_rate=24000,channels=2,pcm=pcm)
    assert _convert(clip,24000,2,lambda _:None) == (pcm,3,"identity")
    down, frames, name = _convert(clip,24000,1,lambda _:None)
    assert (frames,name) == (3,"identity")
    assert struct.unpack("<hhh",down) == (0,2,-2)


def test_bandlimited_filter_rejects_alias_and_preserves_passband():
    def rms(freq):
        source = [round(12000*sin(2*pi*freq*i/48000)) for i in range(4800)]
        pcm = struct.pack("<"+"h"*len(source),*source)
        clip = SimpleNamespace(frames=len(source),sample_rate=48000,channels=1,pcm=pcm)
        out, frames, _ = _convert(clip,16000,1,lambda _:None)
        values = struct.unpack("<"+"h"*frames,out)[100:-100]
        return sqrt(sum(x*x for x in values)/len(values))
    assert rms(1000) > 8000
    assert rms(14000) < 100


@pytest.mark.parametrize("change",["pin","split","rate","channels","insufficient"])
def test_invalid_or_insufficient_plan_rejected(exported,change):
    root, manifest, _ = fixture(exported, 2 if change=="insufficient" else 6)
    p = plan(root, manifest)
    if change == "split":
        p["entries"][0]["split"] = "test" if p["entries"][0]["split"] != "test" else "train"
    kwargs = dict(plan=p, plan_sha256=digest(p),clip_id=p["entries"][0]["clip_id"],
                  revalidate=live,sample_rate=24000)
    if change == "pin": kwargs["plan_sha256"] = "0"*64
    elif change == "rate": kwargs["sample_rate"] = 96000
    elif change == "channels": kwargs["channels"] = 2
    with pytest.raises(ValueError):
        prepare_research_example(root,**kwargs)


@pytest.mark.parametrize("fail_at",[1,2,3])
def test_revocation_during_preparation_fails_closed(exported,fail_at):
    root, manifest, _ = fixture(exported)
    p = plan(root,manifest)
    calls=[]
    def revoke(*args,**kwargs):
        calls.append(1)
        if len(calls)==fail_at:
            raise PermissionError("revoked")
        return live(*args,**kwargs)
    with pytest.raises(PermissionError):
        prepare(root,p,revalidate=revoke)
    assert len(calls)==fail_at


def test_filter_budget(monkeypatch):
    import tunemoves.integrations.gobshite_preparation as module
    monkeypatch.setattr(module,"MAX_FILTER_PRODUCTS",1)
    clip = SimpleNamespace(frames=100,sample_rate=48000,channels=1,pcm=b"\0\0"*100)
    with pytest.raises(ValueError):
        _convert(clip,24000,1,lambda _:None)
