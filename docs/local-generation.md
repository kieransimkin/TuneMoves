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
desktop renderer to audition it. Clip dragging and beat alignment are not
implemented. Model, reported seed, runtime version and the two hashes are
saved; prompts and lyrics remain in the separate private receipt. CLI import
always writes a project copy. Audio is referenced, not moved or overwritten.

This increment verifies the worker boundary and arrangement handoff with
fixture audio. Actual model speed, VRAM, audio quality and duration on Dragon
still need a checkpoint-backed run. Stable Audio, graphical generation,
take comparison, reference conditioning and VibeFlow are subsequent work.
