# Local music generation

TuneMoves can run one prompt-to-music take with the official ACE-Step 1.5
2B Turbo runtime. It does not install ACE-Step, download checkpoints, launch a
server, use a hosted API or edit the current project.

Provision the [official ACE-Step runtime](https://github.com/ACE-Step/ACE-Step-1.5)
in its own Python environment. Make sure its checkout already has the
`checkpoints/acestep-v15-turbo`, `checkpoints/Qwen3-Embedding-0.6B` and
`checkpoints/vae` weights. TuneMoves uses one sample per job without the
optional language-model planner. It requests CUDA with CPU offload by default;
it does not silently fall back to a CPU-only run. Use `--device cpu` deliberately
or `--no-offload` when qualification supports it. Use `--offload-dit` on lower
memory CUDA GPUs to release the diffusion model before decoding. TuneMoves
checks the three installed components and skips upstream automatic provisioning
of the unused language-model planner.

Start with `probe-local`. It reports missing components, runtime import
errors, available CUDA memory and disk space without loading models, writing
a take or downloading assets. Passing preflight is not a generation benchmark.

```powershell
tunemoves probe-local .\generated\take-001 --python C:\ACE-Step\.venv\Scripts\python.exe --ace-root C:\ACE-Step
tunemoves generate-local .\generated\take-001 --python C:\ACE-Step\.venv\Scripts\python.exe --ace-root C:\ACE-Step --caption "Sparse UK garage instrumental, bright Rhodes, shuffled drums" --seconds 15 --bpm 132 --seed 42
tunemoves import-take project.tunemoves.json .\generated\take-001 --start-tick 0 --output project-with-take.tunemoves.json
```

Omit `--lyrics-file` for an instrumental; otherwise provide a local UTF-8
file. A deadline or Ctrl+C stops the local worker. The output directory must
be new. A successful run writes a validated PCM16 WAV and a `take.json`
receipt with the prompt, requested parameters, backend, reported runtime and
effective seed where available, measured WAV shape and SHA-256. Keep the
receipt private if it contains unpublished lyrics. BPM and duration are model
requests, not beat alignment; inspect the take before placing it on a project.

Use **File → Import generated take** on desktop, or `import-take` as above.
TuneMoves verifies the sibling WAV against the receipt, then places the full
take on a new audio track in one undoable edit. The fixed-time block appears
on the shared timeline; its start follows the project tempo map. Use the
desktop renderer to audition it. Clip dragging and source trimming are available; automatic beat alignment is not
implemented. Model, reported seed, runtime version and the two hashes are
saved; prompts and lyrics remain in the separate private receipt. CLI import
always writes a project copy. Audio is referenced, not moved or overwritten.

Dragon qualification: official ACE-Step release v0.1.8 (package 1.5.0), PyTorch
2.7.1 CUDA 12.8, RTX 4060 Ti, Turbo, eight steps, seed 42 and diffusion offload.
It returned 480,000 stereo frames at 48 kHz (10 seconds) in 159 seconds
including startup. This is one observed run, not a performance guarantee.

## Desktop generation

Choose **Generate → Generate local audio**, select the model environment and
an existing parent folder, and give the take a new folder name. The dialog
remembers the paths within the desktop session. You may prefill the paths
with `TUNEMOVES_ACE_PYTHON` / `TUNEMOVES_ACE_ROOT` or
`TUNEMOVES_STABLE_PYTHON` / `TUNEMOVES_STABLE_CACHE`.

Generation runs off the UI thread and shares the render lock. Use **Cancel
generation** to stop the owned worker. Results are written as independent
takes; the source project is never saved or overwritten automatically. If
you opt into placement, the result gets one undoable track only when its
original project and revision are still active. An edited or reopened project
keeps the result on disk without inserting it. Use **Generate → Import last
generated take** to place that result after review.

## Generation history and recovery

Use **Generate → Generation history** to find local takes after restarting.
Select a completed job and choose **Import selected take**; TuneMoves verifies
the job ID and the WAV in its original output folder before offering to place
it. Recovering or viewing history never edits a project or launches a model.
The equivalent headless overview is:

```powershell
tunemoves generation-history
tunemoves generation-history --no-recover --limit 20
```

A local SQLite ledger stores the model, output directory, timestamps and job
state, not prompts, lyrics, credentials or raw worker output. The existing
take receipt is still private and retains the prompt. An OS-owned lock keeps
an active job from being marked interrupted by another TuneMoves process.
After a crash, history marks a job complete only if its own receipt and
complete WAV verify; a partial folder or unrelated receipt is not recovered.
Interrupted jobs are never silently retried. Submit a fresh job into a new
folder; the old folder and anything it contains are left untouched. Older
takes can still be imported directly from their receipts.

The database defaults to the current user's TuneMoves state directory;
set `TUNEMOVES_JOB_DB` to an explicit local file to put it elsewhere. Keep the
database on local storage, not a network share or synced working directory.

## Stable Audio 3 Small

Use a separate [official Stable Audio 3](https://github.com/Stability-AI/stable-audio-3)
environment and an already populated Hugging Face Hub cache. Review the
checkpoint licence and provision the selected model and the runtime's text
encoder/tokenizer dependencies before use. The worker resolves the selected
model's cached snapshot, forces offline Hub access, and will not fetch missing
assets. Neither the Medium models nor hosted generation are enabled here.

```powershell
tunemoves generate-stable .\generated\door-001 --python Z:\StableAudio\.venv\Scripts\python.exe --model-cache Z:\Models\hub --model small-sfx --prompt "Old oak door creaking shut in a dry room" --seconds 4 --seed 42
tunemoves import-take project.tunemoves.json .\generated\door-001 --output project-with-door.tunemoves.json
```

Use `small-music` for instrumental music. TuneMoves records the cached
checkpoint revision and requested seed, and uses the same verified,
no-overwrite take workflow as ACE-Step. The Stable Audio adapter is
fixture-tested, not yet measured with real weights on Dragon. Audio-to-audio,
inpainting and take comparison remain subsequent work.
