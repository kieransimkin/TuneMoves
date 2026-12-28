# TuneMoves contributor and agent rules

Read README.md, MODEL.md, CONTRIBUTING.md and the relevant complete source files
before editing. The product spelling is TuneMoves. The intended repository is
https://github.com/kieransimkin/TuneMoves.

## Product boundaries

- Use FlowProviders for every external hosted service, including job lifecycle,
  uploads, authentication and artifact retrieval. Add missing vendor behavior
  upstream; do not add direct vendor clients, scraping or silent paid fallbacks.
- Use Stemlab for music analysis. Preserve source identity, confidence, timing
  origin and corrected versus estimated evidence. Do not duplicate its models.
- Reuse react-timeline-sequence for every timeline. Generic editing and native
  clock extensions belong in the canonical shared package.
- Native Windows instruments run in Windows. Model environments may be separate.
  Docker is not required. Keep inference and I/O out of any future audio callback.
- Initial scaffold capability is explicit. Never present planned functionality,
  an interface, a catalogue entry or fixture test as a qualified production feature.

## Source and repository care

- Inspect repository/worktree identity, status, branch, exact HEAD and upstream.
  Read complete files at the real base; never patch truncated listings or guessed
  contexts. Preserve unrelated user changes and avoid destructive Git operations.
- Validate patches on their exact base with git apply --check and review the full
  diff. Check git diff --check and relevant behavior before handing work back.
- Keep .gitattributes authoritative: LF text/PowerShell, CRLF BAT/CMD checkout,
  explicit binary exemptions. Do not alter global Git settings.
- Keep runtime projects, model weights, virtual environments, secrets, personal
  paths and cache/build products out of source archives, except the intentional
  generated local web bundle with its licence notices.
- Original research reports are archival inputs. Preserve their bytes and source
  manifest; record corrections or newer implementation facts in dated addenda.

## Cross-platform execution

- Reuse platform.temporary and destination-local atomic writes. Preflight the
  real target parent and execution identity before tests/builds/worker jobs.
- Windows scratch inherits existing ACLs; never take ownership, rewrite ACLs,
  elevate broadly or disable protections to bypass a failed preflight.
- Allocate unique owned scratch per run; close writers before cleanup. Preserve
  child TEMP/TMP/TMPDIR isolation, short socket paths and restored parent state.
  Cleanup failure is a failed check, not successful work with an ignored warning.
- Run focused checks through scripts/check.py. Whole-suite checks are explicit.
  Qualify installed wheels without importing src/. Report the real environment,
  executed checks and native/UI checks that remain outstanding.

## Delivery

- Keep MODEL.md as verified present state and MEMORY.md as dated decisions.
- Keep version metadata, README, examples, schemas and changelog consistent.
- Test the built artifact and inspect archive membership before delivery.
- Publishing, deployment and source packaging are different actions. Follow the
  maintainer's current authorization; do not invent hidden approval gates or
  imply that an unexecuted release or remote CI run happened.

## Observable long-running operations (shared DanceFlow standard)

- Treat every remote-host operation (including loopback services), model load/download/inference, CPU/GPU-heavy task, large disk scan/copy/hash/archive, subprocess, and retry/polling wait as potentially slow. Announce the actual phase before starting; emit elapsed-time heartbeats during indeterminate waits (aim for 10–15 seconds), and real byte/item/frame/step counts when known. Do not fabricate percentages, ETAs, or completion.
- Preserve existing native progress callbacks and job IDs. CLI progress belongs on stderr (or the documented opt-in diagnostic stream); MCP/JSON stdout remains protocol-only. GUI work must stay off the UI thread, marshal progress safely to the UI, display a meaningful phase and elapsed time, and expose cancellation only where supported. Stop heartbeat/timers on success, failure and cancellation.
- Report the safe service/operation, retry attempt, reason/status, remaining deadline and next delay when applicable. Never log credentials, signed URLs, request bodies, private input names or raw sensitive upstream errors. Preserve explicit network/model/paid-use consent, bounded retry/timeouts and cancellation; never add an automatic retry of a billable or non-idempotent request merely to report progress.
- Keep durable artifacts, exact source/runtime identity, review and registry gates distinct from progress. Reuse the canonical component APIs and project-local ignored model caches. Before expensive temporary-file work, verify create/write/read/rename/delete in the intended parent under the actual runtime; do not weaken security settings or move existing caches silently.
- Update README and relevant tests for behavior changes. Use synthetic/mocked slow operations to verify early progress, monotonic elapsed time, clean machine-readable output, and truthful success/failure/cancellation. For GUI changes verify real rendered feedback and responsiveness where the host is available; distinguish unverified host acceptance from passing unit tests.
