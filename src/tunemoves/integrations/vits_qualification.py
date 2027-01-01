"""Check a VITS smoke receipt before retaining qualification evidence.

This validates consistency, not provenance/authenticity. Require trusted job
logs and the exact TuneMoves revision before interpreting an actual run.
"""
import argparse
import json
import math
from pathlib import Path
import re

from .vits_smoke import GIB, HOP, MAX_INFER_HOPS, REVISION, SEED, SOURCE_BLOBS, STEPS, configuration

MAX_RECEIPT_BYTES = 65536


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _pin(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _exact(value, keys):
    return isinstance(value, dict) and set(value) == set(keys)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "Duplicate JSON key")
        result[key] = value
    return result


def verify_receipt(doc, *, device):
    _require(device in ("cpu", "cuda:0"), "Unsupported expected device")
    _require(_exact(doc, (
        "schema", "upstream_revision", "upstream_blobs", "mas_sha256", "torch_version",
        "librosa_version", "numpy_version", "scipy_version", "python_version", "platform",
        "device", "seed", "model", "cuda_version", "device_name", "synthetic_only",
        "real_training_authorized", "parameters", "history", "optimizer_steps",
        "checkpoint_sha256", "checkpoint_bytes", "checkpoint_reloaded", "inference_frames", "cuda_peak",
    )), "Unexpected receipt fields")
    _require(doc["schema"] == "tunemoves.vits-synthetic-smoke.v1"
             and doc["upstream_revision"] == REVISION and doc["upstream_blobs"] == SOURCE_BLOBS
             and _pin(doc["mas_sha256"]), "Unexpected upstream identity")
    _require(doc["device"] == device and type(doc["seed"]) is int and doc["seed"] == SEED
             and json.dumps(doc["model"], sort_keys=True) == json.dumps(configuration(), sort_keys=True),
             "Unexpected device or model profile")
    _require(doc["synthetic_only"] is True and doc["real_training_authorized"] is False
             and doc["checkpoint_reloaded"] is True, "Unexpected qualification authority or reload result")
    for key in ("torch_version", "librosa_version", "numpy_version", "scipy_version", "python_version", "platform"):
        _require(isinstance(doc[key], str) and 0 < len(doc[key]) <= 256, "Missing runtime identity")
    params = doc["parameters"]
    _require(_exact(params, ("generator", "discriminator"))
             and all(_integer(p, 1_000_000, 100_000_000) for p in params.values()),
             "Unexpected model parameter counts")
    steps = doc["optimizer_steps"]
    _require(_exact(steps, ("generator", "discriminator"))
             and all(_integer(v, STEPS, STEPS) for v in steps.values()), "Missing optimizer updates")
    _require(_pin(doc["checkpoint_sha256"])
             and _integer(doc["checkpoint_bytes"], 4*sum(params.values()), 2*GIB)
             and _integer(doc["inference_frames"], HOP, MAX_INFER_HOPS*HOP)
             and doc["inference_frames"] % HOP == 0, "Unexpected checkpoint or inference geometry")
    history = doc["history"]
    _require(isinstance(history, list) and len(history) == STEPS, "Incomplete batch history")
    for index, row in enumerate(history, 1):
        _require(_exact(row, ("batch", "seconds", "generator_loss", "discriminator_loss",
                             "generator_grad_norm", "discriminator_grad_norm", "components"))
                 and _integer(row["batch"], index, index), "Unexpected batch history order")
        for key in ("seconds", "generator_loss", "discriminator_loss",
                    "generator_grad_norm", "discriminator_grad_norm"):
            _require(_number(row[key]), "Nonfinite batch metric")
        _require(row["seconds"] >= 0 and row["discriminator_loss"] >= 0
                 and row["generator_grad_norm"] > 0 and row["discriminator_grad_norm"] > 0,
                 "Invalid gradient or batch metric")
        components = row["components"]
        _require(_exact(components, ("adversarial", "feature", "mel", "duration", "kl"))
                 and all(_number(v) for v in components.values())
                 and all(components[k] >= 0 for k in ("adversarial", "feature", "mel", "duration")),
                 "Invalid loss components")
        _require(math.isclose(row["generator_loss"], sum(components.values()), rel_tol=1e-5, abs_tol=1e-3),
                 "Generator loss does not match components")
    if device == "cpu":
        _require(doc["cuda_peak"] is None and doc["device_name"] is None, "CPU receipt reports CUDA allocation")
    else:
        peak = doc["cuda_peak"]
        _require(isinstance(doc["cuda_version"], str) and bool(doc["cuda_version"])
                 and isinstance(doc["device_name"], str) and bool(doc["device_name"])
                 and _exact(peak, ("allocated", "reserved", "budget"))
                 and all(_integer(v, 1, 7*GIB) for v in peak.values())
                 and peak["allocated"] <= peak["reserved"] <= peak["budget"]
                 and peak["budget"] >= GIB, "Invalid CUDA memory budget or measurements")
    return doc


def read_receipt(path, *, device):
    with Path(path).open("rb") as stream:
        data = stream.read(MAX_RECEIPT_BYTES+1)
    _require(0 < len(data) <= MAX_RECEIPT_BYTES, "Receipt size outside bounds")
    return verify_receipt(json.loads(data, object_pairs_hook=_pairs), device=device)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--device", choices=("cpu", "cuda:0"), required=True)
    args = parser.parse_args()
    read_receipt(args.receipt, device=args.device)
    print("VITS synthetic receipt consistency checks passed")


if __name__ == "__main__":
    main()
