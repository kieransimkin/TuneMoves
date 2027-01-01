"""Synthetic split planning; no participant data or actual registry permissions."""
import copy
import json
import wave

import pytest

from tunemoves.integrations.gobshite_annotations import digest
from tunemoves.integrations.gobshite_dataset import plan_research_dataset
from tunemoves.integrations.gobshite_corpus import load_research_clip
from test_gobshite_corpus import exported, publish, sha


def pin(n):
    return format(n, "064x")


def add(root, template, n, *, speaker=None, group=None, source=None, session=None,
        capture=None, parent=None, legacy=False, matching=False):
    entry = copy.deepcopy(template)
    r, v = entry["record"], entry["review"]
    v["speaker"] = speaker or f"private-speaker-{n}"
    v["dialect"] = "private dialect"
    if matching:
        v["transcript"] = r["candidate"]["text"]
    if legacy:
        del r["review_annotations"]
    r["source"].update(session=session or f"private-session-{n}", pcm_sha256=source or pin(1000+n))
    r["group_sha256"] = group or pin(2000+n)
    r["context"] = {"origin": {"capture_receipt_sha256": capture or pin(3000+n)}}
    grant = dict(speaker=v["speaker"], source_pcm_sha256=r["source"]["pcm_sha256"],
                 group_sha256=r["group_sha256"],
                 capture_receipt_sha256=r["context"]["origin"]["capture_receipt_sha256"],
                 research_basis={"fixture": True}, expires_utc="2099-01-01T00:00:00+00:00")
    r["grant_id"] = digest(grant)
    entry["grant"] = grant
    if parent:
        r["discovery"] = {"parent_source": {"session": f"parent-{n}", "pcm_sha256": parent}}
    pcm = n.to_bytes(2, "little") * entry["audio"]["frames"]
    r["pcm_sha256"] = sha(pcm)
    entry["id"], entry["review_sha256"] = digest(r), digest(v)
    path = root / (entry["id"] + ".wav")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(entry["audio"]["sample_rate"])
        w.writeframes(pcm)
    entry["audio"].update(path=path.name, pcm_sha256=sha(pcm), wav_sha256=sha(path.read_bytes()))
    return entry


def fixture(exported, n=6):
    root, manifest, _ = exported
    template = manifest["entries"][0]
    manifest["entries"] = [add(root, template, i+1) for i in range(n)]
    return root, manifest, template


def live(root, *, expected_manifest_sha256):
    raw = (root / "manifest.json").read_bytes()
    assert sha(raw) == expected_manifest_sha256
    return dict(clips=len(json.loads(raw)["entries"]), manifest_sha256=expected_manifest_sha256,
                training_authorized=False)


def plan(root, manifest, **kwargs):
    return plan_research_dataset(root, manifest_sha256=publish(root, manifest),
                                 revalidate=kwargs.pop("revalidate", live), **kwargs)


def test_deterministic_splits_and_private_reference_plan(exported):
    root, manifest, _ = fixture(exported, 20)
    phases, calls = [], []

    def checked(*args, **kwargs):
        calls.append(1)
        return live(*args, **kwargs)

    result = plan(root, manifest, revalidate=checked, progress=phases.append)
    assert calls == [1]
    assert result == plan(root, manifest)
    assert result["component_count"] == 20 and result["split_state"] == "planned"
    assert [result["splits"][k]["components"] for k in ("train", "validation", "test")] == [16, 2, 2]
    assert sum(x["clips"] for x in result["splits"].values()) == 20
    assert result["splits"]["train"]["frames_by_rate"] == {"48000": 64000}
    assert result["training_authorized"] is result["commercial_use"] is result["public_redistribution"] is False
    assert result["live_revalidation_required"] is True
    assert phases[0] == "Reading pinned research dataset manifest"
    assert phases[-1] == "Dataset plan prepared; training not authorized"
    assert "Checked 20/20 dataset entries" in phases
    raw = json.dumps(result)
    for private in ("private-speaker", "private-session", "private dialect", "corrected text", "hello", ".wav"):
        assert private not in raw
    assert all(x["annotation_state"] == "staged-text-differs" for x in result["entries"])
    # Order of the manifest changes its pin, not the seeded membership.
    manifest["entries"].reverse()
    reordered = plan(root, manifest)
    assert reordered["manifest_sha256"] != result["manifest_sha256"]
    assert reordered["entries"] == result["entries"]


def test_transitive_components_and_parent_link(exported):
    root, manifest, template = fixture(exported)
    a = add(root, template, 21, speaker="same", group=pin(99))
    b = add(root, template, 22, speaker="same", source=pin(88))
    c = add(root, template, 23, speaker="different", parent=pin(88))
    d = add(root, template, 24, group=pin(99))
    e = add(root, template, 25, capture=pin(77))
    f = add(root, template, 26, capture=pin(77))
    g = add(root, template, 27)
    manifest["entries"] = [a,b,c,d,e,f,g]
    result = plan(root, manifest)
    rows = {r["clip_id"]: r for r in result["entries"]}
    assert result["component_count"] == 3
    for connected in ((a,b,c,d),(e,f)):
        assert len({rows[x["id"]]["component_sha256"] for x in connected}) == 1
        assert len({rows[x["id"]]["split"] for x in connected}) == 1
    assert len({rows[x["id"]]["split"] for x in (a,e,g)}) == 3


@pytest.mark.parametrize("n", [1,2])
def test_insufficient_components_are_unassigned(exported,n):
    root, manifest, _ = fixture(exported,n)
    result = plan(root, manifest)
    assert result["split_state"] == "insufficient-independent-components"
    assert result["splits"]["unassigned"]["clips"] == n
    assert {r["split"] for r in result["entries"]} == {"unassigned"}


def test_annotation_status_and_native_reopen(exported):
    root, manifest, template = fixture(exported)
    manifest["entries"] = [add(root, template, 41, legacy=True),
                           add(root, template, 42, matching=True),
                           add(root, template, 43)]
    result = plan(root, manifest)
    assert {r["annotation_state"] for r in result["entries"]} == {
        "legacy","staged-text-matches","staged-text-differs"}
    row = next(r for r in result["entries"] if r["annotation_state"] == "legacy")
    clip = load_research_clip(root, manifest_sha256=result["manifest_sha256"],
                              clip_id=row["clip_id"], revalidate=live)
    assert clip.frames == row["frames"] and sha(clip.pcm) == row["pcm_sha256"]
    assert clip.training_authorized is False


@pytest.mark.parametrize("change", ["duplicate-pcm","speaker","grant","qualification","check","annotation"])
def test_reject_invalid_entry_before_callback(exported,change):
    root, manifest, _ = fixture(exported)
    e = manifest["entries"][0]
    r = e["record"]
    if change == "duplicate-pcm":
        pcm = manifest["entries"][1]["audio"]["pcm_sha256"]
        r["pcm_sha256"] = e["audio"]["pcm_sha256"] = pcm
    elif change == "speaker":
        e["review"]["speaker"] = "wrong"
    elif change == "grant":
        e["grant"]["speaker"] = "wrong"
    elif change == "qualification":
        r["qualification_sha256"] = pin(999)
    elif change == "check":
        e["review"]["checks"]["privacy"] = False
    else:
        r["review_annotations"]["scope"][0] -= 1
    e["id"], e["review_sha256"] = digest(r), digest(e["review"])
    e["audio"]["path"] = e["id"] + ".wav"
    with pytest.raises(ValueError):
        plan(root, manifest, revalidate=lambda *a,**k: pytest.fail("invalid plan called live check"))


@pytest.mark.parametrize("change", ["revoked","receipt","mutation"])
def test_live_validation_failure_never_returns_plan(exported,change):
    root, manifest, _ = fixture(exported)

    def fail(*a, **kw):
        if change == "revoked":
            raise PermissionError("revoked")
        result = live(*a, **kw)
        if change == "receipt":
            result["training_authorized"] = True
        else:
            (root/"manifest.json").write_bytes(b"{}")
        return result

    with pytest.raises((PermissionError,ValueError)):
        plan(root, manifest, revalidate=fail)


def test_seed_bounds(exported):
    root, manifest, _ = fixture(exported)
    for seed in (True,-1,2**32):
        with pytest.raises(ValueError):
            plan(root, manifest, seed=seed)
