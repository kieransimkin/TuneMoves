# MIDI composition and instrument rendering

Version **0.2.0a1** develops the first MIDI-to-audio milestone. It keeps the
existing JSON project schema and preserves the embedded original MIDI. Musical
edits affect the editable performance; they do not erase its embedded source MIDI.

## Desktop workflow

1. Install the desktop extra with `uv sync --locked --extra desktop`, then run
   `uv run --no-sync tunemoves gui`. Import a Type 0/1 MIDI file or create a project.
2. Add or choose a track. Select a note on the shared timeline, then edit its
   pitch, start, duration, velocity or channel. Drag the note body to move time
   and pitch, or its edges to resize. Transpose and quantize affect the selected
   note; with no note selected, they affect the active track's notes. Undo/redo
   restores the preceding content with a new revision.
3. Use **Split MIDI channels** in the track settings to separate a multi-channel
   track before assigning one instrument to each part. This is an explicit,
   undoable edit; channel controller streams are not silently merged.
4. In **Instruments → Assign SoundFont**, choose an existing SF2 bank and one of
   its actual presets. The project saves the path, content hash, bank, program
   and channel. Missing or changed banks produce an actionable error.
5. Choose **Audio → Render for playback**. Work runs outside the UI thread.
   Continue editing if needed; a render of an earlier revision remains a separate
   output and is not attached to the current revision. Cancel stops owned workers.
6. Audition the resulting audio in the shared timeline. Save the project, export
   MIDI, or use **Render and export WAV** for a master and its receipt.

The note inspector's start/duration fields use quarter-note beats beginning at
zero, rounded to the project's ticks per beat. Moving a note preserves its tick
duration across tempo changes. Quantize uses the chosen grid for both start and
end. Click **Clear selection** to return transforms to the active track. Imported
zero-duration pairs remain inspectable; give one a positive duration when editing
its fields. Arrow keys on a focused note edit time/pitch; Shift makes horizontal
steps finer.

The desktop's MIDI program labels are 1–128 and channel labels are 1–16. Python/CLI
records use raw program values 0–127 and channel values 0–15. Track gain, mute and
solo are in the track settings; the native **Instruments → Track level** menu also
sets gain. The tempo panel inserts or replaces a tempo at the specified beat.
This is an offline stereo workflow; live audio scheduling remains planned.

The standalone browser is a read-only preview. Desktop commands carry the current
project ID, native session ID and expected revision, with one request in flight.
Reopening/replacing a project clears old selection, pending requests and audition
audio even if its saved ID/revision are unchanged. A rendered WAV is accepted
only for the current project/session/revision. The separate **Open audio** action
auditions a local file without synchronizing or saving it into the project.

## CLI workflow

```sh
uv run --no-sync tunemoves import-midi input.mid projects/song.tunemoves.json
uv run --no-sync tunemoves show projects/song.tunemoves.json
uv run --no-sync tunemoves notes projects/song.tunemoves.json
uv run --no-sync tunemoves edit projects/song.tunemoves.json --commands edits.json -o projects/edited.tunemoves.json
uv run --no-sync tunemoves assign-soundfont projects/edited.tunemoves.json --track all --soundfont instruments.sf2 --program 0 -o projects/assigned.tunemoves.json
uv run --no-sync tunemoves render projects/assigned.tunemoves.json renders/song.wav --tail 2
uv run --no-sync tunemoves export-midi projects/assigned.tunemoves.json renders/song.mid
```

`show` lists track UUIDs. `notes` lists note IDs and the revision to which they
belong. Replace `all` with a track UUID to select a different preset for each
part. The `all` example assigns the same selected preset/channel to every track;
it does not infer instrument choices. Run `edit --expected-revision N` when
applying a previously prepared edit.
An edit document is one command or an ordered array. Note-ID edits must be the
first operation in a file, because earlier edits can invalidate paired event
indices. Fetch a new snapshot before preparing another note-ID edit. If any command fails, the
CLI does not save a partially edited file. Destination replacement requires
`--force`.

For example, an edit document can rename a track and add an original note:

```json
[
  {"type": "rename_track", "track_id": "TRACK_UUID", "name": "Lead"},
  {"type": "add_note", "track_id": "TRACK_UUID", "pitch": 60,
   "start_tick": 0, "end_tick": 480, "velocity": 96, "channel": 0}
]
```

Read the project's `ticks_per_beat`; 480 ticks is a quarter note only when the
project uses 480 PPQ. Note IDs identify paired on/off event positions within a
specific revision. Fetch fresh IDs after each edit rather than reusing old
indices. The original source MIDI bytes and unrelated events remain intact.

## Instrument and cache behavior

Assigned-instrument rendering requires **FluidSynth 2.4.4 or newer, including its
runtime library**, and a user-selected SoundFont. Set `FLUIDSYNTH_EXE` or pass
`--fluidsynth /path/to/fluidsynth`. No bank is silently
downloaded or substituted. The old `render ... --soundfont bank.sf2` command
remains available for the complete-file General MIDI route.

Assigned rendering isolates each audible track in its own instrument worker,
then mixes stereo output. The selected preset overrides bank/program events in
the render projection only; ordinary MIDI export retains the editable event
stream. MIDI destinations outside TuneMoves therefore choose instruments using
those raw program events or their own assignments.

The cache depends on musical events, timing, SoundFont contents, preset/channel,
backend identity, sample rate and tail policy. A hit requires validated audio
and receipt hashes; missing or altered instrument assets still produce errors.
Changing track gain can reuse instrument audio and produce a new master.

The master receipt records the project identity/revision, track receipts, exact
render settings and output checksum. Failed or cancelled work before publication
preserves an existing output. A cleanup error after publication can coexist with
a complete saved output, and is reported rather than hidden.

Current assigned rendering rejects unsupported SysEx and tracks containing more
than one MIDI channel; it does not pretend to reproduce those routing semantics.
Use explicit channel splitting or the complete-file route where appropriate.

## MIDI text and compatibility

SMF text does not carry a universal encoding declaration. Import defaults to
Latin-1 for compatibility; use `import-midi --text-encoding utf-8` for a file
whose names or lyrics use UTF-8. The selected codec is recorded in project
metadata. New projects export UTF-8; imported projects retain their selected
codec unless `export-midi --text-encoding utf-8` overrides it. The desktop export
dialog offers the same choice. A codec error leaves the old output intact.

## Remaining qualification

The experimental [VST3 offline worker](backends/vst3.md) is available separately.
Qualified native Windows VST3/CLAP hosting, live MIDI/audio scheduling, insert/send routing,
recording and installers remain separate milestones. See the dated validation
record for the real FluidSynth and desktop checks performed for this change;
unit fixtures alone do not qualify a particular driver or third-party plugin.
