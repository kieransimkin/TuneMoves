# Pinned VITS synthetic qualification worker (1 January 2027)

Status: worker implementation and isolated orchestration tests complete.
The real upstream model and CUDA run have **not** been executed.

## Upstream and scope

Use the original VITS implementation (MIT; Copyright 2021 Jaehyeon Kim),
revision `2e561ba58618d021b5b8323d3765880f7e0ecfdb`.
TuneMoves does not vendor its model code, install weights or use its random
dataset split. The worker checks the checkout HEAD and exact Git blob hashes
for the model, loss, helper and alignment sources and licence before imports,
checks module locations, and records the locally built MAS extension's
SHA-256. This is reproducibility evidence for a trusted local build, not
authentication of an arbitrary compiled binary. The extension must be built
from the pinned sources in the same local environment.

The model geometry follows the preceding [architecture decision](2027-01-01-regional-speech-vits.md):
128 hidden/latent channels, 512 filter channels, two heads, four encoder
layers, 256 initial decoder channels, 32 spectral-frame/8192 PCM-frame
segments, 259 byte vocabulary, unconditioned pooled model, full original
multi-period discriminator. Use the original deterministic duration predictor
(`use_sdp=False`) for this first smoke, rather than stochastic duration
sampling, so the predicted inference length can be checked before allocating
latent and alignment tensors. This is an explicit baseline deviation; the
stochastic-duration and regional-conditioning comparisons remain future work.

The only worker input is a fixed generated pair of 220/440 Hz sine tones
and the byte IDs for the synthetic label "test", with 48 spectral frames,
seed 42, one example and two batches. There is no path or option for a
real speech corpus or externally supplied checkpoint. Real VITS generator
and discriminator are instantiated from the pinned source on the selected
device, and the upstream adversarial, feature matching and KL loss functions
are reused. The adapter uses a modern complex STFT and keyword-argument
librosa mel filter in place of the legacy upstream mel_processing.py.
Losses also include duration and 45-weighted log-mel reconstruction.
The synthetic input does not establish intelligible speech or regional
accent learning.

The qualification requires finite scalar losses, finite nonzero clipped
gradient norms, actual parameter updates, binary monotonic alignment with
one token per spectral frame and coverage of every token, and finite
8192-sample generated segments. Two AdamW updates per network must succeed.
Inference checks predicted length before the upstream inference call
(maximum 128 hops); it uses zero latent-noise scale for repeatable evaluation.
Save generator, discriminator and both optimizer states to owned scratch,
hash the checkpoint, reconstruct both networks/optimizers, load with
weights_only=True and verify optimizer step counts plus tolerance-based
inference parity. No persistent model weights are produced: scratch is
cleaned after the run. The receipt's checkpoint digest is evidence of the
temporary roundtrip, not an available artifact.

Explicit CPU or CUDA:0 only; no implicit accelerator fallback. CUDA preflight
uses min(7 GiB, currently free device memory minus 1 GiB), sets the allocator
fraction before model allocation, records actual peak allocated/reserved
memory, and rejects a reserved peak above that budget. This is a PyTorch
allocator budget, not a cap on all driver allocations or other processes.
CPU uses one Torch thread. Require 2 GiB free scratch space in the actual
preflighted destination. Fixed shapes/steps bound workload; use an external
process deadline for hung native code. No automatic network, downloads,
training on participants, or training authorization.

## Run on a qualified local host

Provision an isolated uv model project/runtime with a compatible PyTorch
build for the chosen device, NumPy, SciPy, librosa, Cython and setuptools,
plus a working C compiler and the exact TuneMoves source installed or on its
Python path. Pin the selected environment in a uv lock and record the
compiler, Python, Torch/CUDA, NumPy, SciPy, librosa and Cython versions.
The old upstream requirements.txt targets Python/PyTorch-era dependencies;
do not install it wholesale or silently replace a working CUDA environment.
The CPU orchestration tests here ran on Python 3.13.5 and Torch 2.10.0+cpu;
this is not yet a qualified upstream environment.

Explicitly fetch source (no checkpoints) and build the extension in that
same environment. Example for a POSIX shell; adapt paths to the existing
private model runtime:

```sh
git clone https://github.com/jaywalnut310/vits.git "$VITS_ROOT"
git -C "$VITS_ROOT" checkout --detach 2e561ba58618d021b5b8323d3765880f7e0ecfdb

(
  cd "$VITS_ROOT/monotonic_align"
  mkdir -p monotonic_align
  uv run --project "$MODEL_ENV" --locked python setup.py build_ext --inplace
)

# From a TuneMoves checkout; MODEL_ENV is the separately locked model project.
export PYTHONPATH="$TUNEMOVES_ROOT/src"
timeout 10m uv run --project "$MODEL_ENV" --locked python -m tunemoves.integrations.vits_smoke \
  --upstream "$VITS_ROOT" --device cpu --scratch-root "$PRIVATE_SCRATCH" \
  > "$PRIVATE_RECEIPTS/vits-cpu-smoke.json"
```

Only after CPU succeeds, repeat with `--device cuda:0` and a different
receipt filename on Dragon. Check exit status and complete JSON; the worker
does not print a success receipt on failure. stderr reports phases and
elapsed heartbeats (every ten seconds during indeterminate work). For
Windows use the corresponding locked uv runtime and owned-process timeout;
the command above uses GNU timeout and has not been Windows-qualified.
Keep receipts private; no synthetic audio or checkpoint is published.
The receipt contains exact model configuration, upstream revision/source
and MAS identities, versions, seed, device, parameter counts, per-batch
loss components, gradient norms, elapsed times, optimizer steps, checkpoint
hash/size and reload result, inference frame count, and CUDA peak if run.
There are no measured upstream loss or VRAM values to report yet.

## Executed validation

97 isolated pytest cases passed (eight new orchestration cases and 89
regressions) in 5.18 seconds, Python 3.13.5, PyTorch 2.10.0+cpu,
OMP/MKL threads=1, CUDA unavailable. compileall and CLI --help passed.
Exact tested Git blobs: worker
`ee27701c842fdd3bf0d56b4cc51e06f38e3f0dde` (SHA-256
`d542c059a4c0e15cce968e010de51ad3b6ce158b1582ea6074ebd84340c4139c`);
tests `c0725c6d89d3bcbe012c34dfb28053058d480169` (SHA-256
`c95df21455e8321d8000d5941eb63241f38c9ac7abb286ab5e0eb6533623d8db`).
Reused isolated source subset from the preceding frontend tests. The
orchestration test used two tiny Torch stand-ins, an identity-like mel
matrix, real gradients/AdamW and real Torch checkpoint serialization;
it did not instantiate VITS or exercise the original MAS extension.
Other tests reject a changed source or revision, nonfinite losses,
invalid alignments, excessive inference duration and unavailable CUDA.
Direct git ls-remote to GitHub failed DNS resolution for both TuneMoves
and the original VITS repository. Repository connector access verified
upstream source interfaces and pins, but upstream checkout/build, actual
CPU/CUDA VITS smoke, normal scripts/check.py, installed artifact and real
registry/training remain unexecuted. No participant recordings or actual
model weights were used.

## References (consulted 1 January 2027)

- Kim, J.; Kong, J.; Son, J. (2021), *Conditional Variational Autoencoder
  with Adversarial Learning for End-to-End Text-to-Speech*, ICML,
  PMLR 139:5530–5540. https://proceedings.mlr.press/v139/kim21f.html .
  Architecture reference, not TuneMoves performance evidence.
- Original implementation and licence at the pinned revision:
  https://github.com/jaywalnut310/vits/tree/2e561ba58618d021b5b8323d3765880f7e0ecfdb .
  Inspected models.py, losses.py, train.py, mel_processing.py, commons.py,
  modules.py, attentions.py, transforms.py, monotonic_align sources,
  README, licence, and configs/ljs_base.json. These establish the called
  interfaces, duration predictor choice, upstream loss structure, build
  requirements and legacy compatibility boundary. No moving branch used
  as the runtime identity.


## Hosted CPU qualification path (1 January 2027)

The dedicated [VITS CPU workflow](../../.github/workflows/vits-cpu.yml)
runs the actual upstream generator, full multi-period discriminator and
compiled monotonic alignment extension on Ubuntu 24.04 / Python 3.12.
It is triggered for relevant pull-request and main-branch changes, and
supports manual dispatch. It uses the repository's pinned Actions and
read-only contents permissions, no provider credentials, no corpus data
and no weights download. The only model input is the existing analytic
synthetic fixture. The job deadline is 25 minutes; the actual worker is
limited to ten minutes, with a 30-second termination grace period.

A separate uv-managed runtime resolves direct CPU dependencies from
scripts/vits-cpu-requirements.in and retains the full resolved requirements
with package hashes and installed inventory. The CPU Torch wheel is an
explicit Linux x86-64 CPython 3.12 URL from the official distribution
index (https://download.pytorch.org/whl/cpu/torch/; filename verified
1 January 2027). The exact direct dependencies are pinned; the complete
transitive resolution is recorded per run, not yet a committed universal
lock. Preserve a successful resolved inventory before repeating a
qualification under the same environment. The actual upstream revision,
source blobs and native extension identity remain checked by the worker.

After the actual worker exits successfully, the independent packaged
vits_qualification verifier checks the exact receipt fields and expected
profile, source identity, parameter and checkpoint size bounds, both
optimizer update counts, complete finite ordered losses and gradients,
loss component consistency, inference geometry, and checkpoint reload.
CPU receipts must not claim CUDA allocations. CUDA receipts must include
the expected explicit device and bounded allocated/reserved/budget
measurements. Duplicate JSON keys and oversized receipts are rejected.
This is a consistency check, not cryptographic proof that a JSON file
came from the model. Trust the actual workflow status, logs and exact
TuneMoves revision when accepting evidence; never use unit-test fixtures
as measured model results.

Only successful verified runs publish the artifact
vits-cpu-synthetic-qualification (14-day retention), containing the
receipt, resolved requirements, installed package inventory, compiler
version and TuneMoves revision. No checkpoints, WAVs or participant data
are uploaded. On Dragon, the same verifier can validate a locally
generated CUDA receipt:

```sh
uv run --project "$MODEL_ENV" --locked python -m tunemoves.integrations.vits_qualification \
  "$PRIVATE_RECEIPTS/vits-cuda-smoke.json" --device cuda:0
```

### Local validation of this increment

116 isolated pytest cases passed in 6.41 seconds (19 new receipt checks
and 97 existing regressions), Python 3.13.5 / Torch 2.10.0+cpu,
OMP/MKL threads=1. compileall and verifier CLI --help passed. Exact
tested Git blobs: verifier `1681f0f2f76ac610f3d9bfed0d44152f8b7e5044`,
tests `cff2556491595e4b6adad058d0f16cdf59607ae1`, unchanged worker
`ee27701c842fdd3bf0d56b4cc51e06f38e3f0dde`. YAML parsed, every run
block passed bash -n and all requirement declarations parsed; workflow
blob `edf22bb6846011f6f123c88afb2ed46c2111df4a`, requirements blob
`928e04fb8bce50d1f3e2b8478b1b675cf9e7277c`. Direct GitHub DNS still
fails in the local scratch environment. Actual dependency installation,
upstream MAS compilation, hosted workflow completion and model CPU/CUDA
execution are not established by these local checks. No actual model
metrics, participant data or synthesis training authorization.
