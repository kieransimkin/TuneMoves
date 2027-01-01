# Gobshite speech corpus ingestion

TuneMoves is the intended owner of speech synthesis model training; Gobshite
owns collection, annotation, qualification, final human review and export.
StemLab owns reusable audio analysis. This first consumer increment loads one
research clip into memory; it does not create a dataset, train a model, import
private data into a musical project or authorize reuse.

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
