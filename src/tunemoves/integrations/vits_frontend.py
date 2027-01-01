"""Experimental VITS input tensors; not a trained or qualified synthesis model."""
from dataclasses import dataclass, field
import json
import unicodedata

from .gobshite_annotations import digest
from .gobshite_batch import prepare_research_batch
from .gobshite_corpus import _json, _live_check, _manifest, _read, _require, _root, _sha, MAX_MANIFEST
from .gobshite_preparation import _pcm16

SAMPLE_RATE = 22050
N_FFT = 1024
HOP = 256
SEGMENT = 8192
MAX_TOKENS = 512
MAX_EXAMPLES = 2
MAX_FRAMES = 20 * SAMPLE_RATE
PAD, BOS, EOS = 0, 1, 2
VOCAB_SIZE = 259


def profile():
    """Stable proposed frontend profile; not compatible with stock phone IDs."""
    return dict(schema="tunemoves.vits-input-profile.v1", sample_rate=SAMPLE_RATE,
                channels=1, sample_width=2, n_fft=N_FFT, win_length=N_FFT,
                hop_length=HOP, segment_frames=SEGMENT, spec_channels=N_FFT//2+1,
                spectrum="hann-reflect-linear-magnitude-eps1e-6-v1",
                text_encoding="utf8-bytes-plus3-bos1-eos2-pad0-v1",
                vocab_size=VOCAB_SIZE, max_tokens=MAX_TOKENS,
                max_examples=MAX_EXAMPLES, max_frames=MAX_FRAMES,
                conditioning="pooled-unconditioned-baseline",
                training_authorized=False)


def encode_text(text):
    """Lossless byte IDs; no normalization, phonemization or unknown tokens."""
    _require(isinstance(text, str) and bool(text.strip())
             and not any(unicodedata.category(c) in ("Cc", "Cs") for c in text))
    data = text.encode("utf-8")
    _require(len(data)+2 <= MAX_TOKENS)
    return (BOS, *(b+3 for b in data), EOS)


def decode_text(ids):
    _require(isinstance(ids, (list, tuple)) and 3 <= len(ids) <= MAX_TOKENS
             and all(type(i) is int for i in ids)
             and ids[0] == BOS and ids[-1] == EOS
             and all(3 <= i < VOCAB_SIZE for i in ids[1:-1]))
    text = bytes(i-3 for i in ids[1:-1]).decode("utf-8")
    _require(encode_text(text) == tuple(ids))
    return text


@dataclass(frozen=True)
class VitsInputs:
    split: str
    receipt_json: bytes = field(repr=False)
    text_ids: object = field(repr=False)
    text_lengths: object = field(repr=False)
    spectra: object = field(repr=False)
    spectrum_lengths: object = field(repr=False)
    waveforms: object = field(repr=False)
    waveform_lengths: object = field(repr=False)
    training_authorized: bool = False


def _collate(batch, report):
    """CPU float32 feature extraction and length-masked padding."""
    import torch

    manifest = json.loads(batch.manifest_json)
    _require(_sha(batch.manifest_json) == batch.manifest_sha256
             and batch.training_authorized is False
             and manifest["training_authorized"] is False
             and manifest["split"] == batch.split
             and manifest["sample_rate"] == SAMPLE_RATE
             and manifest["channels"] == 1
             and 1 <= len(batch.examples) == len(manifest["entries"]) <= MAX_EXAMPLES)
    checked = []
    for example, ref in zip(batch.examples, manifest["entries"], strict=True):
        receipt = json.loads(example.receipt_json)
        _require(example.training_authorized is False
                 and receipt["training_authorized"] is False
                 and receipt["split"] == batch.split
                 and receipt["clip_id"] == ref["clip_id"]
                 and _sha(example.receipt_json) == ref["receipt_sha256"]
                 and _sha(example.pcm) == ref["pcm_sha256"]
                 and example.sample_rate == SAMPLE_RATE and example.channels == 1
                 and SEGMENT <= example.frames == ref["frames"] <= MAX_FRAMES
                 and len(example.pcm) == 2*example.frames)
        ids = encode_text(example.final_transcript)
        # A monotonic path needs at least one spectral frame per input token.
        _require(len(ids) <= example.frames//HOP)
        checked.append((example, ref, ids))
    checked.sort(key=lambda item: (-item[0].frames, item[1]["clip_id"]))
    lengths = [e.frames for e, _, _ in checked]
    tokens = [len(ids) for _, _, ids in checked]
    spec_lengths = [n//HOP for n in lengths]
    with torch.no_grad():
        window = torch.hann_window(N_FFT, dtype=torch.float32, device="cpu")
        waveforms = torch.zeros((len(checked), 1, max(lengths)), dtype=torch.float32, device="cpu")
        spectra = torch.zeros((len(checked), N_FFT//2+1, max(spec_lengths)), dtype=torch.float32, device="cpu")
        text_ids = torch.full((len(checked), max(tokens)), PAD, dtype=torch.long, device="cpu")
        for i, (e, _, ids) in enumerate(checked):
            report(f"Extracting VITS inputs {i+1}/{len(checked)}")
            wave = torch.frombuffer(_pcm16(e.pcm), dtype=torch.int16).to(torch.float32)/32768
            padded = torch.nn.functional.pad(wave[None, None, :], ((N_FFT-HOP)//2,)*2,
                                             mode="reflect").reshape(-1)
            stft = torch.stft(padded, n_fft=N_FFT, hop_length=HOP, win_length=N_FFT,
                              window=window, center=False, normalized=False,
                              onesided=True, return_complex=True)
            spec = (stft.real.square()+stft.imag.square()+1e-6).sqrt()
            _require(spec.shape == (N_FFT//2+1, spec_lengths[i])
                     and bool(torch.isfinite(spec).all()))
            waveforms[i, 0, :e.frames] = wave
            spectra[i, :, :spec_lengths[i]] = spec
            text_ids[i, :len(ids)] = torch.tensor(ids, dtype=torch.long, device="cpu")
        receipt = _json(dict(schema="tunemoves.vits-inputs.v1",
            profile_sha256=digest(profile()), batch_sha256=batch.manifest_sha256,
            split=batch.split, entries=[dict(clip_id=ref["clip_id"], receipt_sha256=ref["receipt_sha256"],
                waveform_frames=e.frames, spectrum_frames=e.frames//HOP, text_tokens=len(ids))
                for e, ref, ids in checked], torch_version=str(torch.__version__),
            live_revalidation_required=True, training_authorized=False))
        return VitsInputs(batch.split, receipt, text_ids, torch.tensor(tokens, dtype=torch.long, device="cpu"),
                          spectra, torch.tensor(spec_lengths, dtype=torch.long, device="cpu"),
                          waveforms, torch.tensor(lengths, dtype=torch.long, device="cpu"))


def prepare_vits_inputs(directory, *, plan, plan_sha256, split, clip_ids,
                        revalidate, progress=None, cache_directory=None, retention_seconds=None):
    """Prepare one bounded model-input batch with the existing live corpus path."""
    _require(isinstance(clip_ids, (list, tuple)) and 1 <= len(clip_ids) <= MAX_EXAMPLES)
    report = progress if progress is not None else lambda _: None
    batch = prepare_research_batch(directory, plan=plan, plan_sha256=plan_sha256,
        split=split, clip_ids=clip_ids, revalidate=revalidate, sample_rate=SAMPLE_RATE,
        channels=1, progress=report, cache_directory=cache_directory,
        retention_seconds=retention_seconds)
    inputs = _collate(batch, report)
    report("Revalidating corpus after VITS input extraction")
    root = _root(directory)
    source_pin = json.loads(batch.manifest_json)["source_manifest_sha256"]
    raw, _, entries = _manifest(root, source_pin)
    _live_check(root, source_pin, len(entries), revalidate)
    _require(_read(root / "manifest.json", MAX_MANIFEST) == raw)
    report("VITS inputs prepared; training not authorized")
    return inputs
