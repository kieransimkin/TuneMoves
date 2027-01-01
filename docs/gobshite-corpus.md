# Gobshite speech corpus ingestion

TuneMoves is the intended owner of speech synthesis model training; Gobshite
owns collection, annotation, qualification, final human review and export.
StemLab owns reusable audio analysis. The consumer loads reviewed research clips into memory and can prepare a
reference-only dataset split plan. It does not materialize a training dataset,
train a model, import private data into a musical project or authorize reuse.

The historical wire identifier `gobshite.sonicmoves-research-corpus.v1`
remains unchanged for compatibility. The actual consumer product and
repository are **TuneMoves**. The scoped annotation conformance module is the
producer reference from Gobshite PR #146 (Git blob
`6ef891ec037c4473ec9e24adc30b747ddc4850de`), retained with its provenance
header. Keep its semantics synchronized with the producer.

## API

```python
from functools import partial
from tunemoves.integrations.gobshite_corpus import load_research_clip

# In an explicitly configured local environment with Gobshite installed:
# corpus is the original private, research-only Gobshite Corpus instance.
revalidate = partial(
    corpus.revalidate,
    qualification_report=qualification_report,
    qualification_sha256=qualification_sha256,
    # Supply original reuse-audit inputs as required by the export.
)
clip = load_research_clip(
    export_directory,
    manifest_sha256=expected_manifest_sha256,
    clip_id=selected_clip_sha256,
    revalidate=revalidate,
    progress=report_phase,
)
```

The caller must supply the trusted live registry callback, not a callback or
receipt derived from an untrusted manifest. Bind the actual original registry
and qualification inputs; do not substitute a cached success receipt.
The callback validates the whole pinned manifest, current rights, qualification,
review and native audio against the registry. Forward its native progress
callback in the bound arguments for long revalidation operations. The importer
reports its own safe phases without private paths, text or audio bytes.

The consumer validates the non-commercial/private research restrictions,
manifest SHA-256, selected immutable record and final review digests,
approved checklist, exact native clock and filename. It requires a matching
live revalidation receipt; a callback exception aborts loading. It then verifies
the selected WAV and PCM hashes, native PCM16 format and frame count, and
rechecks the manifest bytes. Bounds: 500 entries, 128 MiB manifest and
32 MiB selected WAV. No resampling, copying to disk or network access occurs.
The caller must protect the in-memory data and discard it when no longer
needed. Audio and metadata bytes are excluded from the object's repr.

`ResearchClip.entry_json` preserves the complete selected entry as canonical
UTF-8 JSON. `staged_annotations_json` is None for legacy clips or contains the
reference clip-relative native-frame view. Original source scope, sample rate,
bundle and revision digests are retained. Word and phone boundaries describe
the staged transcript, even when final text was corrected. The
`final_transcript_matches` flag is literal equality, not proof of alignment;
listening intervals are categorical, not calibrated quality measurements.
No new independent phone verification is asserted.

The returned object is a point-in-time snapshot, **not a lease or training
permission**. A future dataset/training pipeline must enforce current rights
and explicit authorization, group/speaker-disjoint splitting, evidence
eligibility and revocation handling. Do not treat the train-candidate label
as a final split or authorization.

## Validation and remaining work

Twelve isolated pytest cases passed (Python 3.13.5, 0.18 s), using synthetic
PCM, manifest and a simulated live callback. The copied importer and test
Git blobs match this branch; the conformance module is copied exactly with
a two-line provenance header. Compileall passed. The tests cover exact
native samples, corrected transcript handling, legacy clips, research
restrictions, simulated revocation, invalid receipts, manifest identity,
duplicate IDs and changes after revalidation. Full repository checkout
failed to resolve github.com, so the normal scripts/check.py workflow,
installed wheel qualification and actual Gobshite registry integration
were not executed locally. No real recordings or training were used.


## Deterministic research dataset planning (1 January 2027)

```python
from tunemoves.integrations.gobshite_dataset import plan_research_dataset

plan = plan_research_dataset(
    export_directory,
    manifest_sha256=expected_manifest_sha256,
    revalidate=revalidate,  # Same trusted original-registry callback as above.
    seed=42,
    progress=report_phase,
)
```

The planner uses the same bounded manifest parser, entry/annotation validation
and live receipt check as the native clip loader. It checks every entry and
requires the reviewed speaker, source PCM, capture receipt and group identities
to match the digest-bound research grant. Exact duplicate clip PCM is rejected.
The original registry must revalidate the entire pinned manifest, current rights,
qualification and audio before any plan is returned. A callback failure,
inconsistent receipt or manifest mutation aborts the plan. A callback remains a
trusted application dependency; this is not a replacement for Gobshite's live
checks or a continuing rights lease.

Split planning uses connected components of recorded identities: reviewed
speaker alias, source recording session, capture receipt, collection group,
source PCM digest, and discovery parent source PCM/session where present.
Transitive links keep the entire component in one split. A seeded SHA-256
ranking is deterministic for the same membership and seed, independent of
manifest entry ordering. The allocation approximates 80/10/10 **by component
count**: validation and test each receive max(1, floor(components/10)) when
there are at least three components, and the rest go to train. With fewer than
three, all entries remain unassigned. This does not claim balanced duration,
dialect coverage, distinct physical speakers, near-duplicate detection, or
independence across separate exports. An operator must inspect the split
distribution before use. Never combine independently planned exports as if
their splits were mutually independent.

The `tunemoves.research-dataset-plan.v1` object contains the exact manifest and
qualification digests, seed, allocation rule, split state, component count,
per-split clip/component totals and exact native frame totals grouped by sample
rate, plus clip, review, WAV and PCM digests, original audio format, component
identity, split and annotation evidence status. It contains no raw speaker
aliases, recording sessions, transcripts, audio or paths. The plan itself is
private research metadata. The annotation state distinguishes legacy absence,
staged text matching final text and staged text differing from final text;
none implies independently verified phone boundaries.

The plan is returned in memory, without making extra audio copies, publishing
files or resampling. To inspect a referenced clip, call load_research_clip with
the plan's manifest digest and the referenced clip ID and the trusted live
callback again. Compare the resulting pinned identity and native format to
the planned entry. Neither the plan nor a loaded clip authorizes training.
Actual training needs a separately authorized, rights-revalidated dataset
preparation and training workflow, stable holdout policy and revocation
handling. Existing historical wire identifiers remain unchanged.

### Validation

27 isolated pytest cases passed in 0.48 s (15 new planning cases and 12 existing
loader cases, Python 3.13.5); compileall passed. The five tested module/test Git
blobs match the branch: planner `a8b342aad066e8cd678acdb0559e89ea28ffac59`,
shared loader `94b0f8ff1a060820d21b48a86d1d54f9fb817ae1`, annotation helper
`b49fb59e0ce11e9e2a1ed79060100c17a955d539`, planner tests
`95c92831c522405bc72bda954bed8aff375adb7b` and loader tests
`9d5c731b9fa8f59bc26a8aeef22b04da3948c62e`. Tests cover deterministic
membership, transitive grouping, insufficient components, private reference
output, annotation-state distinctions, native PCM reloading, exact duplicate
PCM rejection, invalid entry bindings and simulated revocation/receipt/manifest
failures. Full checkout again failed to resolve github.com. The normal
scripts/check.py workflow, installed wheel qualification and actual live
Gobshite registry integration were not executed; the live callback was simulated
with synthetic manifests and PCM. No participant recordings or training.


## Bounded model-input preparation (1 January 2027)

```python
from tunemoves.integrations.gobshite_annotations import digest
from tunemoves.integrations.gobshite_preparation import prepare_research_example

# Retain the expected plan digest independently when reviewing the plan.
example = prepare_research_example(
    export_directory, plan=plan, plan_sha256=expected_plan_sha256,
    clip_id=selected_clip_sha256, revalidate=revalidate,
    sample_rate=24000, channels=1, progress=report_phase,
)
```

This API prepares one example in memory. The output rate is explicitly chosen
by the caller, not inferred from a model; supported rates are 8–48 kHz.
It recomputes the exact pinned split plan against the manifest and rejects
unassigned/insufficient components or modified splits. It requires current
full-manifest registry revalidation during replanning, again during native
clip loading, and once more after conversion. A failure at any check aborts
the example; these are snapshots, not an ongoing lease. Three complete
revalidations per example are deliberately conservative and can be expensive;
this is not an optimized minibatch loader.

The native PCM is unchanged when rate and channels match. Stereo may be
averaged into mono, with nearest-even PCM16 quantization and saturation.
Different rates use the existing TuneMoves Blackman-windowed sinc filter,
with clip-edge constant extension and no neighbouring recording access.
There is no gain normalization, silence removal, time stretching, pitch
alteration or added information from upsampling. Output duration is rounded
to the nearest frame with ties up; processing is bounded to 2,880,000 output
frames and 100 million filter products per example. Unsupported or excessive
work is rejected rather than silently switching to lower-quality filtering.
Phase and actual converted-frame progress are reported through the callback.
Floating-point results are reproducible within the tested runtime; bitwise
cross-platform equivalence has not been qualified.

The original native annotation view remains separate from the derived
output-clock view. Every clip-relative integer word, phone and categorical
acoustic boundary is mapped using exact rational arithmetic, nearest-frame
rounding with ties up. If any interval collapses, the complete derived view
is withheld and the receipt says collapsed-boundary; no duration is invented.
Both views refer exclusively to the staged transcript. The final text is
returned separately, with no claim that its phonetic alignment is verified.
Legacy entries have no annotation view.

The immutable prepared-example receipt binds plan, manifest, clip, final
review and component digests, original split and native WAV/PCM identity,
output format and PCM digest, filter/downmix/rounding policy and native and
derived annotation digests. Private PCM, transcripts and annotations are
excluded from repr. This function writes no files, performs no network
requests, and does not create a persistent training dataset or authorize
training. The caller must protect and discard in-memory research content;
explicit training authorization, efficient batch access and revocation
management remain future work.

### Validation

Forty isolated pytest cases passed (13 new preparation cases and 27 prior
regressions) in 0.51 seconds on Python 3.13.5; compileall passed. Exact tested
Git blobs: preparation module `ca423966de781af0a8488037de3b3daccdfd1522`,
tests `c4d949db78b4230f5bc142db1d54fef0eedebb7e`, shared resampler
`dd21ce3ad7896a937a2a2ac558b7758630c481bf`, plus the five existing
module/test blobs identified in the preceding section. Synthetic checks
cover identity conversion, resampled PCM and receipt repeatability,
stereo downmix, synthetic passband/alias suppression, exact frame rounding,
collapsed timing, altered plans, bounds and simulated revocation at all
three validation stages. Direct checkout failed to resolve github.com.
Full scripts/check.py, actual registry integration, installed wheel
qualification and real model preparation remain unexecuted. No actual
participant recordings or synthesis training were used.


## Bounded single-split batch preparation (1 January 2027)

```python
from tunemoves.integrations.gobshite_batch import prepare_research_batch

batch = prepare_research_batch(
    export_directory, plan=plan, plan_sha256=expected_plan_sha256,
    split="train", clip_ids=selected_training_clip_ids,
    revalidate=revalidate, sample_rate=24000, channels=1,
    progress=report_phase,
)
```

The batch API recomputes the exact pinned single-export split plan once and
uses the same native WAV/PCM verification and preprocessing implementation
as individual preparation. Only explicit unique clip identities in one
assigned split are accepted. No partial examples are returned: the trusted
original-registry callback must succeed during planning and again after all
conversions, and the original manifest bytes must still match. Each selected
WAV is independently checked against its pinned bytes and native PCM hash.
A four-example batch reduces twelve full-manifest revalidations from the
individual API to two, without skipping per-clip integrity checks. Neither
callback receipt is a continuing rights lease.

Batches contain at most 16 examples, 64 MiB of retained serialized PCM,
transcript, annotation and receipt bytes (including the batch manifest),
and 200 million estimated filter products. Per-example output-frame and
filter-work limits still apply. These are payload/work budgets, not a
bound on peak process RSS: manifest parsing and conversion intermediates
require additional memory. PCM output size and filter cost are checked
before conversion. Final retained metadata is checked before return.
Progress reports safe phases, example counts and actual output frame counts.

The returned immutable PreparedBatch contains a tuple of private prepared
examples and canonical UTF-8 manifest bytes with their SHA-256. The
`tunemoves.research-prepared-batch.v1` manifest binds source manifest,
qualification, plan, split, output format, each clip/component identity,
per-example receipt and PCM hashes, frame count and annotation state.
Entries are ordered by clip identity regardless of request order. It
contains no raw transcripts, speaker aliases, paths or audio. Per-example
receipts and native/derived annotation semantics are unchanged. The
manifest is suitable for later private persistence but this increment
does not write it to disk, cache audio or implement reuse of derivatives.
The batch is a point-in-time private research result, not permission to
train; no persistent cache should bypass fresh revalidation.

### Validation

57 isolated pytest cases passed in 1.08 s (17 new batch cases and 40 prior
regressions); compileall passed on Python 3.13.5. Exact tested branch Git
blobs: batch module `c147032c86dbf5332470ebb0ab9bcbbb93ded0e0`, batch tests
`d39c24a3957451307447817c7de4a0448bb442f0`, refactored corpus loader
`bc68fd9a238a056bb7bd89bbb2ab259184fe98cc`, preparation module
`6f93074e88c383794a1e75a559460dc7025aeba6`, and unchanged planner,
annotation helper, resampler and previous test blobs documented above.
Synthetic checks cover single-example parity, deterministic order, exactly
two simulated live checks, split mixing, request and budget rejection,
tampered WAV, insufficient components, manifest mutation and failed
initial/final checks. GitHub checkout DNS still fails; full scripts/check.py,
installed-wheel qualification, real registry integration, cross-platform
qualification and persistent cache/materialization remain outstanding.
No participant recordings or model training were used.


## Private persistent preprocessing cache (1 January 2027)

Batch preparation can reuse per-clip converted PCM across overlapping
batches, while retaining the same pinned-source, split and receipt semantics.
Explicitly provision a canonical absolute private directory outside the
export tree. On POSIX the directory must belong to the current user and
permit no group/other access; on Windows the operator must establish a
suitable inherited private ACL. The existing temporary-storage helper
preflights that destination; no permissions are broadened. Pass both
configuration arguments to opt into persistent private-data retention:

```python
batch = prepare_research_batch(
    export_directory, plan=plan, plan_sha256=expected_plan_sha256,
    split="train", clip_ids=selected_training_clip_ids,
    revalidate=revalidate, sample_rate=24000, channels=1,
    cache_directory=private_cache_directory, retention_seconds=3600,
    progress=report_phase,
)

from tunemoves.integrations.gobshite_cache import (
    read_cached_batch_manifest, purge_research_cache,
)

# Reference metadata only; not a live-rights receipt or audio access API.
saved = read_cached_batch_manifest(
    private_cache_directory, manifest_sha256=batch.manifest_sha256,
)
# Schedule expired-entry cleanup in the operator's maintenance workflow.
purge_research_cache(private_cache_directory, expired_only=True)
# On known revocation, purge all derivatives of the affected source export.
purge_research_cache(
    private_cache_directory, source_manifest_sha256=plan["manifest_sha256"],
)
```

The dedicated SQLite database has a cache application ID and schema version;
ordinary files, private directory ownership/permissions on POSIX, and
sidecar locations are checked. SQLite rollback journaling and a write
transaction cover the operation; concurrent writers may encounter the
five-second database timeout. Only converted PCM and canonical reference
batch manifests are stored, never transcripts or annotation views. PCM
keys bind the exact source manifest, clip, native PCM identity/format,
output rate/channels, resampler/preprocessing profile and runtime
fingerprint. Manifests are keyed by their content SHA-256. Both payload
hashes and lengths are checked. This is integrity checking in a trusted
private storage boundary, not authentication against a writer able to
replace both cache content and digests. Bump the cache recipe profile
when conversion arithmetic changes.

Every cached batch still recomputes the pinned split plan and performs
both full live registry checks, plus per-clip native WAV/PCM verification.
Only resampling is skipped; native and derived annotation views, final
transcript and per-example receipts are reconstructed from the current
validated source. A corrupted cached entry fails closed. No batch or new
derivative is returned/committed if final validation fails. There is no
cached audio read API without the live-checked preparation path.

Retention must be 1 second to 7 days and is capped at the bound grant's
expiry (the earliest selected grant expiry for a batch manifest). Hits
never extend retention; shorter configured retention shortens existing
entries. Expired rows are inaccessible and are pruned on successful cache
operations or explicit purge. Known revocations require explicit purge
by original manifest; failed live validation blocks use but does not
silently destroy previously stored rows. Maintenance must run even when
no further preparation is requested. The store evicts earliest-expiring
rows to enforce 512 MiB of logical payload and 2,048 rows, not a maximum
physical SQLite file size, process RSS, or transient journal size.
Metadata can outlive an evicted PCM row and does not guarantee that a
derivative is resident. SQLite secure_delete is enabled; it is not
filesystem secure erasure, and backups/snapshots require separate
retention controls. The cache is plaintext private research material,
not a publication or training authorization. Omit both cache arguments
to preserve the existing no-persistence behavior.

### Validation

73 isolated pytest cases passed in 1.74 s (16 new and 57 previous
regressions) on Python 3.13.5; compileall passed. The initial cache test
fixture was incorrectly nested inside the synthetic export; the directory
guard rejected it and the fixture was moved outside the export before
the final run. Exact tested Git blobs: cache
`89387d88a86c98b68da90f6f68f3af27db220f1b`, batch
`d527244002081efacfc6f3f0dcff493dffa87d92`, preparation
`42bf9cbc6fef7648d7453d1fb49fade39479240d`, shared temporary helper
`5741e23c6bbd4762d9e4366fcd0602909425bc1c`, cache tests
`ee804d10c2434adb511c9b7cfc001b2213e28e20`, updated dataset fixture
`66424ba2baac2fe23dca7746314a5ce22a632a2a`. Remaining loader,
planner, resampler and test files unchanged. Tests exercise real
SQLite and destination preflight, overlapping batch reuse (two hits
and one conversion, identical examples/receipts), pinned metadata
readback, grant-capped expiry, shorter retention, quotas, tampering,
revocation rollback and explicit purge. Full checkout again failed to
resolve github.com; normal scripts/check.py, installed artifact,
Windows ACL behavior and real Gobshite registry integration are
unexecuted. No participant recordings or training were used.


## Experimental VITS model-input frontend

The [regional speech architecture decision](research/2027-01-01-regional-speech-vits.md)
selects VITS as the first local model family. The implemented input frontend
uses the live-checked batch path to prepare up to two 22.05 kHz mono examples,
lossless UTF-8 byte IDs, linear magnitude spectra and explicit lengths.
The byte vocabulary is an experimental pooled baseline, not compatible with
stock phoneme embeddings. No verified phonetic targets are inferred. The
frontend revalidates the prepared source after extracting CPU tensors. The
model backend, regional conditioning, actual training and GPU qualification
remain unimplemented. See the decision record for actual synthetic test
results, references, profile and proposed gates.
