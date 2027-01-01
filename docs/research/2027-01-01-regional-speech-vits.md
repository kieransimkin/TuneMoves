# Regional speech synthesis architecture decision — 1 January 2027

Status: research selection and experimental CPU input frontend implemented.
See the subsequent [pinned synthetic worker addendum](2027-01-01-vits-synthetic-smoke.md)
for the upstream integration adapter; actual upstream model execution, real
training and accelerator qualification remain open.
This dated addendum does not modify the archival December 2026 research reports.

## Decision

Select a compact VITS-family system as the first controlled local baseline.
Use the existing Gobshite qualification/review/export and TuneMoves preparation
pipeline. Initial comparison is a pooled text-to-waveform model without
individual speaker conditioning. The next model experiment adds a reviewed
regional accent condition, with shared weights across speakers. Do not train
one model per "certified geezer" or equate a region with a person's identity.
Regional conditioning must be qualified separately; neither the current
frontend nor an upstream multi-speaker trainer implements it.

| Candidate | Decision | Reason / limitation |
| --- | --- | --- |
| VITS (Kim et al., 2021); OHF Piper | First implementation family | Joint waveform and duration/alignment learning, established multi-speaker implementation and documented custom token support. Piper reports user success on 8 GB but its reference runs mostly used substantially larger GPUs; this is not Dragon evidence. |
| Qwen3-TTS 12Hz 0.6B Base | Comparison after resource qualification | Current upstream fine-tuning guide documents single-speaker supervision with reference audio, not the required speaker-independent regional model. Do not confuse checkpoint inference fit with training fit. |
| FastSpeech 2 + HiFi-GAN | Separate controlled-duration research comparison | Explicit pitch/energy/duration and spectrogram-vocoder interfaces suit later independently verified evidence. Present manual phones refer to staged text and have no independently verified timing; do not force corrected text onto those durations. |
| VCTK 0.92 | Potential external benchmark/source | Read English from multiple accents and a controlled recording setup, not a proxy for natural street/radio speech or an automatic licence grant. Check source terms and overlap before import. |

Use a pinned upstream VITS/Piper revision in an isolated model environment
once its licence, dependency, build, custom-ID and split interfaces have been
verified. Do not duplicate upstream model code unnecessarily. Piper's default
dataset split is not the Gobshite connected-component split: supply explicitly
pinned train/validation membership via a qualified adapter and keep test
completely out of training and selection. Verify implementation, not merely
CLI documentation. No checkpoint is selected or downloaded in this increment.

## Input contract implemented here

```text
Gobshite live checked export
    -> TuneMoves connected-component split plan
    -> native clip / private derivative cache / bounded batch
    -> final reviewed text + exact prepared mono PCM
    -> fixed text IDs + linear magnitude spectrum + lengths
    -> (planned) VITS encoder / monotonic alignment / latent flow
    -> (planned) waveform decoder / adversarial training
```

The first baseline uses fixed lossless UTF-8 byte IDs: PAD=0, BOS=1, EOS=2,
byte value + 3, 259 embeddings. No Unicode normalization, spelling
standardization, number expansion, unknown-token replacement, inferred phoneme
sequence or extra blank interleaving. This is a text-byte control experiment,
not a phonemizer. A later matched comparison will use a pinned accent-aware
phonemizer and assess pronunciation errors; it must preserve distinctions
rather than silently dropping unfamiliar IPA symbols. Byte IDs are deliberately
incompatible with stock phoneme embedding tables. No stock checkpoint can be
loaded wholesale as if its vocabulary matched; from-scratch baseline, or
explicitly qualified compatible acoustic/decoder weight transfer, is necessary.

Use 22,050 Hz mono PCM16, normalized to float32 by division by 32768. The
linear one-sided spectrum has 513 channels, FFT/window 1024, hop 256,
periodic Hann, reflect padding of 384 samples on each end, center disabled
and square-root magnitude with 1e-6 added to squared magnitude. Retain
floor(samples/256) spectral frames. This follows the input geometry of
upstream VITS configurations, not an asserted bit-identical upstream port.
Each spectrum is computed before batch padding; return independent lengths.
The segment geometry is 8192 samples (32 spectral hops). No waveform
trimming or loudness modification. No auxiliary duration targets from
unverified or changed transcript alignment.

The frontend accepts at most two examples of one assigned split, each at
most 20 seconds and at least one segment, at most 512 tokens including
BOS/EOS. Reject impossible monotonic-alignment geometry (fewer spectral
frames than text tokens), invalid controls, blank text and oversized input;
do not truncate or discard a clip silently. Sort by descending waveform
length then clip digest. Receipts bind the exact input profile, prepared
batch, ordered clip/preparation references and tensor lengths, plus the
PyTorch runtime version. This is in-memory CPU input extraction, not a
persistent tensor cache, a rights receipt, trained model, or claim of
cross-platform bitwise reproducibility.

```python
from tunemoves.integrations.vits_frontend import prepare_vits_inputs

inputs = prepare_vits_inputs(
    export_directory, plan=plan, plan_sha256=expected_plan_sha256,
    split="train", clip_ids=selected_clip_ids, revalidate=revalidate,
    progress=report_phase,
)
# inputs.text_ids/text_lengths, inputs.spectra/spectrum_lengths,
# inputs.waveforms/waveform_lengths; all on CPU.
```

PyTorch is imported only for feature extraction. Use a separately managed,
pinned local model environment (uv, no automatic weight fetch or remote
fallback); no new core dependency. The wrapper uses existing batch preparation,
including optional explicitly configured private PCM cache, and a third full
live check against the prepared source manifest after tensor extraction.
No returned inputs if this final check fails. The caller must retain private
data only under its approved retention/rights policy.

## Dragon qualification plan

Target host: RTX 4060 Ti 8 GB VRAM / 32 GB RAM. These are hardware constraints,
not measured free capacity. Start from 1 example per microbatch, 8192-sample
decoder segments, seed 42, a proposed smaller 128-channel text/latent model
(versus the published reference 192), 4 encoder layers, 2 attention heads,
512 filter channels, 256 initial decoder channels and [8,8,2,2] upsampling.
All dimensions are hypotheses until forward/backward qualification. Record
actual parameter count including discriminators, optimizer state, peak
allocated/reserved VRAM and wall time. No automatic CPU/GPU fallback or
unbounded training. Use float32 for the first finite-loss smoke; qualify
mixed precision and accumulation separately. Budget at least 1 GiB headroom
on the 8 GiB device (peak reserved <=7 GiB) and check available memory before
each bounded launch. No model downloads or training runs in this increment.

| Stage | Proposed acceptance gate (not measured results) |
| --- | --- |
| 0 — Input geometry (this change) | Lossless text, exact waveform/spectral length, deterministic padding, reject impossible alignments and failed live checks. |
| 1 — Synthetic model smoke | Real VITS generator/discriminator forward and backward, finite loss/gradients, two optimizer steps, checkpoint save/reload, bounded inference, exact runtime/source identity. CPU first; separately prove CUDA memory headroom, no hidden fallback. |
| 2 — Data eligibility | Independently approved and active rights for intended research training; pinned dataset/splits, no overlapping connected components, adequate per-region independent speakers in validation and test. Record counts/hours and unresolved labels, no fabricated regional balance. |
| 3 — Regional conditioning | Bind a reviewed dialect-to-region mapping, deterministic region vocabulary defined before training, training support for every evaluated label, explicit unknown/unmapped rejection. Separate speaker-disjoint evaluation; unseen speakers must not require unseen learned speaker embedding IDs. Compare pooled versus regional condition on matched prompts. |
| 4 — Bounded real fit | Pre-authorized private run; fixed steps/seed/config, finite losses, monitored resource headroom, exact checkpoint and dataset lineage. Do not treat training loss alone as quality or accent success. |
| 5 — Evaluation and promotion | Held-out speakers and source groups; separate validation and untouched test; normalized ASR WER/CER with raw transcript preservation, independent accent classifier with per-region confusion and calibrated held-out performance, blind listener naturalness/accent plausibility, pause/duration/F0 and pronunciation contrasts. Report sample counts, missing cases and uncertainty; assess identity leakage and memorization. Require approval and current rights before any distribution. |

Before real training, create a versioned training authorization and run receipt,
record exact source grants, recheck active registry rights at run start and
defined boundaries, and abort/quarantine derived artifacts if source rights
change. Neither a cache nor a prepared input receipt authorizes model training.
Do not claim a regional voice from a synthetic fixture.

## Sources consulted (verified 1 January 2027)

1. Kim, J.; Kong, J.; Son, J. (2021). *Conditional Variational Autoencoder
   with Adversarial Learning for End-to-End Text-to-Speech*. ICML, PMLR 139,
   5530–5540. https://proceedings.mlr.press/v139/kim21f.html ;
   https://arxiv.org/abs/2106.06103 . Supports selection of jointly trained
   text-conditioned waveform, stochastic duration and alignment architecture.
   Paper quality results are not TuneMoves or regional evaluation results.
2. Original VITS authors, implementation and VCTK model configuration.
   https://github.com/jaywalnut310/vits ;
   https://github.com/jaywalnut310/vits/blob/main/configs/vctk_base.json .
   Supports the 22.05 kHz, FFT/hop, segment and reference multi-speaker geometry.
   Moving branch consulted; immutable revision and executable integration
   still need to be qualified.
3. Open Home Foundation Voice, Piper training guide and data implementation.
   https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/TRAINING.md ;
   https://github.com/OHF-Voice/piper1-gpl/blob/main/src/piper_tts/train/vits/dataset.py .
   Supports custom IDs, multi-speaker training and reported 8 GB user trials;
   default split behavior needs explicit adapter verification. Guide and
   indexed source snippets consulted, not a pinned installed trainer.
4. Qwen Team, Qwen3-TTS official project and fine-tuning guide.
   https://github.com/QwenLM/Qwen3-TTS ;
   https://github.com/QwenLM/Qwen3-TTS/blob/main/finetuning/README.md .
   Supports the current documented 0.6B/1.7B single-speaker fine-tuning
   comparison; multi-speaker support is not established by this guide.
5. Ren, Y. et al. (2021). *FastSpeech 2: Fast and High-Quality End-to-End
   Text to Speech*. ICLR. https://arxiv.org/abs/2006.04558 .
   Supports duration, pitch and energy conditioning comparison.
6. Kong, J.; Kim, J.; Bae, J. (2020). *HiFi-GAN: Generative Adversarial Networks
   for Efficient and High Fidelity Speech Synthesis*. NeurIPS 33.
   https://arxiv.org/abs/2010.05646 ;
   https://papers.neurips.cc/paper_files/paper/2020/hash/c5d736809766d46260d816d8dbc9eb44-Abstract.html .
   Supports a separate spectrogram-to-waveform comparison, not measured local
   speed or audio quality.
7. Yamagishi, J.; Veaux, C.; MacDonald, K. (2019). *CSTR VCTK Corpus:
   English Multi-speaker Corpus for CSTR Voice Cloning Toolkit (version 0.92)*.
   University of Edinburgh. https://doi.org/10.7488/ds/2645 ;
   https://datashare.ed.ac.uk/items/30e7453c-9ea8-48b4-8e18-f96d0dc62928 .
   Supports the possible controlled multi-accent comparison corpus (110 speakers
   described by the source). Dataset not acquired, imported or approved here.

## Executed validation

89 isolated tests passed (16 new frontend tests plus 73 previous regressions)
in 6.80 seconds on Python 3.13, PyTorch 2.10.0+cpu, CUDA unavailable.
OMP_NUM_THREADS=1 and MKL_NUM_THREADS=1 for the test process. compileall passed.
The new local source and test Git blob hashes match the exact committed
frontend `400151fa9cc89e7822fa7d8e4b8f413d6042ddbe` and test
`055d5c79a7ee414d3590e626e5a186eff569e6d9`. Existing batch/cache and fixture
blobs match merged PR #10; isolated scratch reused that validated source
subset. Synthetic PCM fixtures exercised actual CPU PyTorch STFT, dtype,
finite values, deterministic tensors/receipt, length and padding checks,
invalid text/IDs, short clips, impossible alignment, tampered PCM, batch
bounds and simulated revocation after tensor extraction. No real training,
generator/discriminator instantiation, GPU allocation, voice sample, live
registry check or participant data. Direct git ls-remote failed DNS
resolution for github.com; full checkout, scripts/check.py and installed
artifact qualification remain unexecuted.
