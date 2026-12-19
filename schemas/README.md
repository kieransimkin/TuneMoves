# Schema boundary

`project.schema.json` describes the canonical JSON emitted by `Project.to_dict()`.
The Python loader also accepts a few dataclass defaults for compatibility within
schema 1. Runtime validation additionally checks ordered timing maps, Mido message
semantics, distinct identities, exact source hashes and bounded document sizes.

`timeline-snapshot.schema.json` describes the read-only bridge into the existing
timeline UI. It is deliberately distinct from the editable project. The preview
has explicit display limits; the project retains the full MIDI event data.

Future schemas require documented migrations. Do not reinterpret an existing
schema number or silently drop unsupported MIDI/analysis fields.
