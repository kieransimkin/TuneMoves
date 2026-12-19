# Initial repository implementation addendum

**Date:** 19 December 2026

**Product:** TuneMoves
**Purpose:** distinguish the initial repository and newer integration evidence
from the preserved research snapshot.

## Name and archive scope

The confirmed name is **TuneMoves**, following **DanceMoves**, with `tunemoves`
for the Python package and command. The archive is an initial repository foundation. The root README lists
its implemented commands, diagnostics, adapters and verification. The full
development plan remains the product target; its release gates are not marked
complete merely because their types or directories exist.

The original plan's working title, "An All-in-One Music Production Tool", is kept
inside the historical report. Its filename and content are unchanged. This
addendum and the repository documentation provide the product name and current
implementation context.

## FlowProviders 0.2.0 supersedes the 0.1.0 observation

Section 13.1 of the preserved development plan records an inspection of the
earlier FlowProviders 0.1.0 text-oriented contract. A later change on the same date
provides the universal media interface:

- [Merge commit d985fd3de6946fedda062004dcad731f6482a8ea](https://github.com/kieransimkin/FlowProviders/commit/d985fd3de6946fedda062004dcad731f6482a8ea)
- [PR #2](https://github.com/kieransimkin/FlowProviders/pull/2)
- [Universal provider guide](https://github.com/kieransimkin/FlowProviders/blob/main/docs/universal-providers.md)
- [Provider coverage](https://github.com/kieransimkin/FlowProviders/blob/main/docs/provider-coverage.md)

The current 0.2.0 interface includes `UniversalProviderClient`,
`InferenceRequest`, `InputFile` and `InferenceResult`, with submission, job
polling/waiting, supported cancellation and artifact handling. The package
requires Python 3.12+. Buffered HTTP and asynchronous media operations are
implemented upstream; realtime speech/video WebSockets are outside that scope.

Accordingly, TuneMoves should adopt the real universal interface rather than
implement the plan's proposed replacement media-provider contract locally.
WP05 now includes adoption and remaining gaps; it is not an instruction to
rebuild the universal interface from scratch. Provider-specific D22–D28 work still
requires the exact supported endpoint, model, operation and account capability.
The presence of an operation family does not establish every named vendor/model
as executable.

The integration report distinguishes a built/merged 0.2.0 package from public
PyPI publication. Dependency installation must use the verified source or release
configured by the repository; do not assume an unpublished package can be resolved
from the public index.

## Foundation format versus production format

The first project format uses inspectable JSON and MIDI ticks/PPQ. This is a
limited implementation step toward the plan's complete musical, performance,
audio-asset and revision model. Arbitrary rational positions, SQLite asset
metadata, command history, full mixing and plugin-state recovery remain explicit
work. Existing saves need migrations when the schema grows.

The optional desktop/shared-timeline integration is a preview until real musical
editing and transport contracts meet the acceptance gates. The initial archive
does not establish low-latency live MIDI, VST compatibility, instrument quality,
Dragon model performance or hosted-account entitlement.

## Evidence and future updates

The copied reports retain their original scientific references, patent records,
model licence qualifications and published-versus-verified distinctions.
[source-manifest.json](../source-manifest.json) records their original bytes.
[discovery-backlog.json](discovery-backlog.json) translates all D01–D38 and P01–P05
entries into a machine-readable planning index. Its target component labels are
proposed ownership, not claims that those modules already exist.

Later implementation updates should add tested versions, exact dependency
revisions, accepted scope, actual hardware evidence and completed gates. Update a
research conclusion when new evidence warrants it, preserving the dated record
and explaining the change.
