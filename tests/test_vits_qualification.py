"""Synthetic receipt fixtures only; never evidence of an actual model run."""
import json

import pytest

from tunemoves.integrations import vits_smoke as smoke
from tunemoves.integrations.vits_qualification import read_receipt, verify_receipt


def fixture(device="cpu"):
    components = dict(adversarial=1.0, feature=2.0, mel=3.0, duration=4.0, kl=-0.5)
    return dict(schema="tunemoves.vits-synthetic-smoke.v1",
                upstream_revision=smoke.REVISION, upstream_blobs=dict(smoke.SOURCE_BLOBS),
                mas_sha256="a"*64, torch_version="fixture", librosa_version="fixture",
                numpy_version="fixture", scipy_version="fixture", python_version="fixture",
                platform="fixture", device=device, seed=smoke.SEED, model=smoke.configuration(),
                cuda_version=None if device=="cpu" else "fixture",
                device_name=None if device=="cpu" else "fixture",
                synthetic_only=True, real_training_authorized=False,
                parameters={"generator":10_000_000,"discriminator":20_000_000},
                history=[dict(batch=i,seconds=1.0,generator_loss=sum(components.values()),
                              discriminator_loss=1.0,generator_grad_norm=1.0,
                              discriminator_grad_norm=2.0,components=dict(components))
                         for i in (1,2)],
                optimizer_steps={"generator":2,"discriminator":2},
                checkpoint_sha256="b"*64, checkpoint_bytes=360_000_000,
                checkpoint_reloaded=True, inference_frames=1024,
                cuda_peak=None if device=="cpu" else dict(allocated=smoke.GIB,
                    reserved=2*smoke.GIB,budget=7*smoke.GIB))


@pytest.mark.parametrize("device", ["cpu","cuda:0"])
def test_consistent_receipt_shape(device,tmp_path):
    receipt=fixture(device)
    path=tmp_path/"receipt.json"
    path.write_text(json.dumps(receipt))
    assert read_receipt(path,device=device)==receipt


@pytest.mark.parametrize("change", [
    "source", "config", "device", "authority", "reload", "standin", "steps", "partial",
    "order", "nan", "zero-gradient", "loss-sum", "checkpoint", "inference", "extra",
])
def test_reject_incomplete_or_inconsistent_receipt(change):
    r=fixture()
    if change=="source": r["upstream_revision"]="0"*40
    elif change=="config": r["model"]["n_speakers"]=1
    elif change=="device": r["device"]="cuda:0"
    elif change=="authority": r["real_training_authorized"]=True
    elif change=="reload": r["checkpoint_reloaded"]=False
    elif change=="standin": r["parameters"]["generator"]=1
    elif change=="steps": r["optimizer_steps"]["generator"]=1
    elif change=="partial": r["history"].pop()
    elif change=="order": r["history"].reverse()
    elif change=="nan": r["history"][0]["components"]["kl"]=float("nan")
    elif change=="zero-gradient": r["history"][0]["generator_grad_norm"]=0
    elif change=="loss-sum": r["history"][0]["generator_loss"]=10.
    elif change=="checkpoint": r["checkpoint_bytes"]=1
    elif change=="inference": r["inference_frames"]=1025
    else: r["extra"]=True
    with pytest.raises(ValueError):
        verify_receipt(r,device="cpu")


def test_cuda_budget_and_cpu_separation():
    r=fixture("cuda:0")
    r["cuda_peak"]["reserved"]=8*smoke.GIB
    with pytest.raises(ValueError):
        verify_receipt(r,device="cuda:0")
    r=fixture()
    r["cuda_peak"]={"allocated":1,"reserved":2,"budget":3}
    with pytest.raises(ValueError):
        verify_receipt(r,device="cpu")


def test_duplicate_keys_and_oversized_file(tmp_path):
    path=tmp_path/"receipt.json"
    path.write_text('{"schema":"x","schema":"y"}')
    with pytest.raises(ValueError,match="Duplicate"):
        read_receipt(path,device="cpu")
    path.write_bytes(b" "*65537)
    with pytest.raises(ValueError,match="size"):
        read_receipt(path,device="cpu")
