# TuneMoves documentation

TuneMoves is the DanceFlow music and audio production application. The product name
is **TuneMoves**; its Python package and command use `tunemoves`.

## Start here

| Document | Purpose |
| --- | --- |
| [Architecture](architecture.md) | Component ownership, timing and persistence boundaries. |
| [Integration contracts](integration-contracts.md) | FlowProviders, Stemlab, the shared timeline and local workers. |
| [Roadmap](roadmap.md) | Delivery order and concrete acceptance gates. |
| [Foundation decision](decisions/0001-foundation.md) | Initial language, licensing and reuse decisions. |
| [Implementation addendum](planning/2026-12-19-implementation-addendum.md) | What changed between the research snapshot and this repository. |
| [Discovery backlog](planning/discovery-backlog.json) | All 38 research discoveries and five patent records mapped to planned work. |
| [Repository conventions](repository-conventions.md) | Cross-platform repository and runtime fixes inherited from the ecosystem. |
| [Validation](validation.md) | Performed source, package and archive checks, with native qualification limits. |
| [MIDI production](midi-production.md) | Current editing, instrument assignment, rendering and export workflow. |
| [0.2 validation](validation-0.2.md) | Evidence and remaining qualification for the first implementation milestones. |

The root [README](../README.md) describes commands that this version actually
implements. The roadmap and research specifications describe future work; a
listed model or provider is not an installed or enabled backend.

## Complete research and development plan

The three original reports are retained **byte-for-byte**. Their snapshot date is
19 December 2026. Source URLs, qualifications, implementation proposals and
research limitations are part of those records.

1. [Music and audio model research](research/Music-and-Audio-Models-Research-2026-12-19.md)
   compares frontier services, downloadable weights, licensing and suitability
   for Dragon's RTX 4060 Ti 8GB / 32GB RAM configuration.
2. [Architectures, scientific papers and patents](research/Music-Audio-Architectures-Papers-and-Patents-2026-12-19.md)
   explains generation layers, citation tracing, recent papers and the bounded
   patent search.
3. [Detailed development plan](planning/All-in-One-Music-Tool-Development-Plan-2026-12-19.md)
   contains the full product design, 38 discovery-to-implementation specifications,
   five patent mappings, integrations, training work and acceptance criteria.

The original reports refer to companion filenames in prose; use the links above
to navigate across the `research/` and `planning/` directories. No original source
link has been rewritten. [source-manifest.json](source-manifest.json) records each
file's size and SHA-256 checksum.

## Regional speech synthesis research

- [Pinned VITS synthetic qualification worker (1 January 2027)](research/2027-01-01-vits-synthetic-smoke.md) — bounded training/checkpoint smoke command, isolated orchestration evidence and unexecuted upstream CPU/CUDA gates.

- [VITS architecture decision and input frontend (1 January 2027)](research/2027-01-01-regional-speech-vits.md) — selected experimental baseline, implementation evidence, cited comparisons and outstanding training/accelerator gates.
- [Gobshite corpus consumer](gobshite-corpus.md) — private ingestion, split planning, preparation and cache contracts.

## Reading status correctly

- **Repository foundation:** the implemented scope listed in the root README and
  exercised by the included checks.
- **Planned integration:** a design or contract awaiting an end-to-end
  implementation and qualification.
- **Research entry:** an investigation which may require new training, different
  hardware, permission or an upstream release.
- **Hosted capability:** executable only when the installed FlowProviders adapter
  and the user's account expose the required operation.

The development plan's FlowProviders 0.1.0 observation is historical. Read the
dated addendum for the subsequently verified 0.2.0 universal interface. It does
not establish support for every provider described in the research.
