"""Synthetic native WAV and annotation handoff; no participant recordings."""
import hashlib
import json
import wave

import pytest

from tunemoves.integrations.gobshite_corpus import CHECKS, PURPOSE, SCHEMA, load_research_clip
from tunemoves.integrations.gobshite_annotations import digest


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def publish(root, manifest):
    raw = json.dumps(manifest, ensure_ascii=False).encode()
    (root / "manifest.json").write_bytes(raw)
    return sha(raw)


@pytest.fixture
def exported(tmp_path):
    pcm = b"\x01\x00" * 4000
    word = dict(text="hello", start=13000, end=14000, phones=["ə"])
    annotations = dict(schema="gobshite.scoped-review-annotations.v1", bundle_sha256="a"*64,
        binding=dict(item_id="b"*64, prepared_sha256="c"*64, observation_sha256="d"*64,
                     frames=10000, source_start=10000),
        revisions={k:dict(sha256="e"*64, revision=1) for k in ("transcript","phonetic","acoustic")},
        coordinate_system="absolute-native-source-frames", sample_rate=48000,
        scope=[12500,16500], applies_to="staged-transcript",
        words=[dict(bundle_word_index=1,text="hello",start=13000,end=14000,
                    phones=[dict(phone="ə",start=13000,end=14000)])],
        acoustic_intervals=[dict(start=13000,end=14000,background="clean",overlap="absent",
                                music="absent",clipping="not-audible",clarity="clear")],
        phone_boundaries_independently_verified=False,acoustic_scores_calibrated=False,
        training_authorized=False)
    record = dict(schema="gobshite.synthesis-corpus.v1",qualification_sha256="f"*64,
        source=dict(start=10000,end=20000,rate=48000,channels=1),
        candidate=dict(start=12500,end=16500,text="hello"),pcm_sha256=sha(pcm),
        observations=dict(observation_sha256="d"*64),
        reviewed_candidate_evidence=dict(words=[word]),review_annotations=annotations)
    review = dict(decision="approved",transcript="corrected text",checks=dict.fromkeys(CHECKS,True),
                  corrected_text_has_verified_alignment=False)
    key = digest(record)
    path = tmp_path / (key+".wav")
    with wave.open(str(path),"wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(pcm)
    entry = dict(id=key,record=record,review=review,review_sha256=digest(review),
        split="train-candidate",audio=dict(path=path.name,sample_rate=48000,channels=1,
            frames=4000,sample_width=2,pcm_sha256=sha(pcm),wav_sha256=sha(path.read_bytes())))
    manifest = dict(schema=SCHEMA,purpose=PURPOSE,commercial_use=False,public_redistribution=False,
        training_authorized=False,requires_live_rights_revalidation=True,
        qualification_sha256="f"*64,entries=[entry])
    return tmp_path,manifest,pcm


def receipt(root, *, expected_manifest_sha256):
    assert sha((root / "manifest.json").read_bytes()) == expected_manifest_sha256
    return dict(clips=1,manifest_sha256=expected_manifest_sha256,training_authorized=False)


def load(root, manifest, callback=receipt, **kwargs):
    return load_research_clip(root,manifest_sha256=publish(root,manifest),
        clip_id=manifest["entries"][0]["id"],revalidate=callback,**kwargs)


def test_native_import_and_corrected_transcript_separation(exported):
    root,manifest,pcm=exported
    phases=[]
    result=load(root,manifest,progress=phases.append)
    assert result.pcm==pcm and result.frames==4000 and result.sample_rate==48000
    assert json.loads(result.entry_json)==manifest["entries"][0]
    view=json.loads(result.staged_annotations_json)
    assert view["final_transcript_matches"] is False
    assert view["staged_words"][0]["phones"]==[dict(phone="ə",start=500,end=1500)]
    assert view["acoustic_intervals"][0]["start"]==500
    assert result.training_authorized is False
    assert "corrected text" not in repr(result) and "pcm=" not in repr(result)
    assert phases==["Reading pinned research manifest",
        "Revalidating live corpus rights, qualification and manifest",
        "Reading selected native WAV and verifying PCM",
        "Research clip verified; training not authorized"]


@pytest.mark.parametrize("field",["commercial_use","public_redistribution","training_authorized"])
def test_research_restrictions_cannot_be_relaxed(exported,field):
    root,manifest,_=exported
    manifest[field]=True
    with pytest.raises(ValueError):
        load(root,manifest,lambda *a,**k: pytest.fail("must reject before revalidation"))


def test_revocation_blocks_import(exported):
    root,manifest,_=exported
    def revoked(*args,**kwargs):
        raise PermissionError("revoked")
    with pytest.raises(PermissionError):
        load(root,manifest,revoked)


@pytest.mark.parametrize("change",[{"training_authorized":True},{"clips":2},{"manifest_sha256":"0"*64}])
def test_wrong_live_receipt_rejected(exported,change):
    root,manifest,_=exported
    def invalid(*a,**kw):
        return {**receipt(*a,**kw),**change}
    with pytest.raises(ValueError):
        load(root,manifest,invalid)


def test_wav_changed_after_live_check(exported):
    root,manifest,_=exported
    def changed(*a,**kw):
        result=receipt(*a,**kw)
        path=root/manifest["entries"][0]["audio"]["path"]
        path.write_bytes(path.read_bytes()+b"changed")
        return result
    with pytest.raises(ValueError):
        load(root,manifest,changed)


def test_manifest_changed_after_live_check(exported):
    root,manifest,_=exported
    def changed(*a,**kw):
        result=receipt(*a,**kw)
        (root/"manifest.json").write_bytes(b"{}")
        return result
    with pytest.raises(ValueError):
        load(root,manifest,changed)


def test_legacy_clip_without_annotations(exported):
    root,manifest,pcm=exported
    entry=manifest["entries"][0]
    del entry["record"]["review_annotations"]
    old=root/entry["audio"]["path"]
    entry["id"]=digest(entry["record"])
    entry["audio"]["path"]=entry["id"]+".wav"
    old.rename(root/entry["audio"]["path"])
    result=load(root,manifest)
    assert result.staged_annotations_json is None and result.pcm==pcm


def test_manifest_pin_and_duplicate_ids(exported):
    root,manifest,_=exported
    publish(root,manifest)
    with pytest.raises(ValueError):
        load_research_clip(root,manifest_sha256="0"*64,clip_id=manifest["entries"][0]["id"],
                           revalidate=receipt)
    manifest["entries"].append(manifest["entries"][0])
    with pytest.raises(ValueError):
        load(root,manifest)
