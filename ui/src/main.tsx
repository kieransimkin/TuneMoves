import { useEffect, useRef, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { TimelineSequence, type TimelineLane, type TimelineNote, type TimelineNoteEditKind } from "react-timeline-sequence";
import "react-timeline-sequence/styles.css";
import { demo, editableNote, validateSnapshot, type EditableNoteItem, type ProjectLane, type ProjectSnapshot } from "./snapshot";
import { commandPayload, nativeStatus, renderedAudio, secondsToTick, timelineEditCommand, type CommandEnvelope, type ProjectCommand } from "./commands";
import { AudioClipLane } from "./AudioClipLane";
import { ClipInspector } from "./ClipInspector";
import { MixAutomationControls } from "./MixAutomationControls";
import { curvePoints } from "./automation";
import "./styles.css";

type Selection = { trackId: string; noteId: string } | null;
type AudioSource = { url: string; name: string; source: "local" | "render"; revision?: number };
let initialSnapshot: unknown;
window.tunemovesLoadProject = value => { initialSnapshot = value; return true; };

function NoteInspector({ project, lane, note, enabled, send, error }: {
  project: ProjectSnapshot; lane?: ProjectLane; note?: EditableNoteItem; enabled: boolean;
  send: (command: ProjectCommand) => void; error: (message: string) => void;
}) {
  const [pitch, setPitch] = useState(String(note?.pitch ?? 60));
  const [start, setStart] = useState(String((note?.start_tick ?? 0) / project.ticks_per_beat));
  const [duration, setDuration] = useState(String(note ? (note.end_tick - note.start_tick) / project.ticks_per_beat : 1));
  const [velocity, setVelocity] = useState(String(note?.velocity ?? 96));
  const [channel, setChannel] = useState(String((note?.channel ?? 0) + 1));
  function submit(event: FormEvent, add = false) {
    event.preventDefault(); if (!lane || !enabled) return;
    const values = [pitch, start, duration, velocity, channel];
    if (values.some(value => !value.trim() || !Number.isFinite(Number(value)))) { error("Enter a finite number in every note field."); return; }
    const p = Number(pitch), v = Number(velocity), c = Number(channel), s = Number(start), d = Number(duration);
    if (!Number.isInteger(p) || p < 0 || p > 127 || !Number.isInteger(v) || v < 1 || v > 127 ||
        !Number.isInteger(c) || c < 1 || c > 16 || s < 0 || d <= 0) { error("Use MIDI pitch 0–127, velocity 1–127, channel 1–16 and a positive duration."); return; }
    const startTick = Math.round(s * project.ticks_per_beat), endTick = startTick + Math.max(1, Math.round(d * project.ticks_per_beat));
    if (!Number.isSafeInteger(startTick) || !Number.isSafeInteger(endTick)) { error("Note position is too large."); return; }
    if (note && !add) send({ type: "update_note", track_id: lane.id, note_id: note.id,
      changes: { pitch: p, start_tick: startTick, end_tick: endTick, velocity: v, channel: c - 1 } });
    else send({ type: "add_note", track_id: lane.id, pitch: p, start_tick: startTick, end_tick: endTick, velocity: v, channel: c - 1 });
  }
  return <section className="inspector" aria-labelledby="note-heading">
    <div className="panel-heading"><div><p className="eyebrow">NOTE DETAILS</p><h2 id="note-heading">{note ? `MIDI ${note.pitch}` : "Add a note"}</h2></div><span>{note ? "Selected note" : lane?.title ?? "Create a track first"}</span></div>
    <form onSubmit={submit}>
      <fieldset disabled={!enabled || !lane} className="note-fields">
        <label>Pitch <input aria-label="Note pitch" type="number" min="0" max="127" step="1" value={pitch} onChange={e => setPitch(e.target.value)} /></label>
        <label>Start in beats <input aria-label="Note start in beats" type="number" min="0" step="any" value={start} onChange={e => setStart(e.target.value)} /></label>
        <label>Duration in beats <input aria-label="Note duration in beats" type="number" min={1 / project.ticks_per_beat} step="any" value={duration} onChange={e => setDuration(e.target.value)} /></label>
        <label>Velocity <input aria-label="Note velocity" type="number" min="1" max="127" step="1" value={velocity} onChange={e => setVelocity(e.target.value)} /></label>
        <label>Channel <input aria-label="Note channel" type="number" min="1" max="16" step="1" value={channel} onChange={e => setChannel(e.target.value)} /></label>
        <div className="field-actions"><button className="primary" type="submit">{note ? "Apply note" : "Add note"}</button>
          {note && <><button type="button" onClick={event => submit(event, true)}>Add copy</button><button type="button" onClick={() => lane && send({ type: "delete_note", track_id: lane.id, note_id: note.id })}>Delete note</button></>}
        </div>
      </fieldset>
    </form>
    <p className="panel-help">Beats are quarter notes, starting at zero. Values round to {project.ticks_per_beat} ticks per beat. Select a note to inspect it; drag its body or edges to edit.</p>
  </section>;
}

function TrackInspector({ lane, enabled, send }: { lane?: ProjectLane; enabled: boolean; send: (command: ProjectCommand) => void }) {
  const [name, setName] = useState(lane?.title ?? "");
  const [gain, setGain] = useState(String(lane?.mixer.gain_db ?? 0));
  return <section className="inspector track-inspector" aria-label="Track settings">
    <div className="panel-heading"><div><p className="eyebrow">TRACK</p><h2>{lane?.title ?? "No track selected"}</h2></div><span>{lane?.instrument?.kind === "soundfont" ? "SoundFont assigned" : "No instrument"}</span></div>
    <fieldset disabled={!enabled || !lane}>
      <form className="inline-form" onSubmit={event => { event.preventDefault(); if (lane && name.trim()) send({ type: "rename_track", track_id: lane.id, name: name.trim() }); }}>
        <label>Track name <input maxLength={512} value={name} onChange={e => setName(e.target.value)} /></label><button type="submit">Rename</button>
      </form>
      <form className="inline-form mixer" onSubmit={event => { event.preventDefault(); const value = Number(gain); if (lane && gain.trim() && Number.isFinite(value) && value >= -96 && value <= 12) send({ type: "set_mixer", track_id: lane.id, gain_db: value }); }}>
        <label>Gain (dB) <input type="number" min="-96" max="12" step="0.5" value={gain} onChange={e => setGain(e.target.value)} /></label><button type="submit">Set gain</button>
        <button type="button" aria-pressed={lane?.mixer.mute ?? false} onClick={() => lane && send({ type: "set_mixer", track_id: lane.id, mute: !lane.mixer.mute })}>Mute</button>
        <button type="button" aria-pressed={lane?.mixer.solo ?? false} onClick={() => lane && send({ type: "set_mixer", track_id: lane.id, solo: !lane.mixer.solo })}>Solo</button>
      </form>
      <div className="toolbar"><button disabled={lane?.audio_track} onClick={() => lane && send({ type: "split_track_channels", track_id: lane.id })}>Split MIDI channels</button><button className="subtle-danger" onClick={() => lane && send({ type: "remove_track", track_id: lane.id })}>Remove track</button></div>
    </fieldset>
    <p className="panel-help">Choose instruments and render the project from the desktop menus. A changed note or mixer setting invalidates the last render.</p>
  </section>;
}

function App() {
  const [project, setProject] = useState<ProjectSnapshot>(demo);
  const projectRef = useRef(project);
  const [native, setNative] = useState(!!window.tunemovesNative);
  const [pending, setPending] = useState<string | null>(null);
  const pendingRef = useRef<string | null>(null);
  const [selection, setSelection] = useState<Selection>(null);
  const [clipId, setClipId] = useState("");
  const selectedClip = useRef("");
  const chooseClip = (id: string) => { selectedClip.current = id; setClipId(id); };
  const [dropTrack, setDropTrack] = useState<string | null>(null);
  const [trackId, setTrackId] = useState(demo.lanes[0]?.id ?? "");
  const [automationId, setAutomationId] = useState("");
  const [audio, setAudio] = useState<AudioSource | null>(null);
  const [mediaLength, setMediaLength] = useState<{ url: string; seconds: number }>();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("Original demo notes. The standalone browser is read-only; open the desktop app to compose.");
  const [gridBeats, setGridBeats] = useState("0.25");
  const [tempo, setTempo] = useState("120");
  const [tempoBeat, setTempoBeat] = useState("0");
  const [newTrackName, setNewTrackName] = useState("New track");
  const jsonInput = useRef<HTMLInputElement>(null), audioInput = useRef<HTMLInputElement>(null);
  const playhead = useRef(0);

  useEffect(() => {
    const nativeReady = () => {
      const ready = typeof window.tunemovesNative?.command === "function";
      setNative(ready);
      if (ready && projectRef.current.editing.enabled) setNotice("Project ready. Edits use the desktop project history; save from the File menu.");
    };
    nativeReady(); window.addEventListener("tunemoves-native-ready", nativeReady);
    window.tunemovesLoadProject = value => {
      try {
        const snapshot = validateSnapshot(value);
        const previous = projectRef.current;
        projectRef.current = snapshot; setProject(snapshot);
        if (previous.project_id !== snapshot.project_id || previous.revision !== snapshot.revision || previous.session_id !== snapshot.session_id) { setAudio(null); setSelection(null); }
        if (previous.project_id !== snapshot.project_id || previous.session_id !== snapshot.session_id) {
          pendingRef.current = null; setPending(null); chooseClip(""); setAutomationId(""); playhead.current = 0;
        }
        setDropTrack(null);
        const clipTrack = selectedClip.current && snapshot.lanes.find(lane => lane.audio_clips?.some(clip => clip.id === selectedClip.current));
        setTrackId(current => clipTrack ? clipTrack.id : snapshot.lanes.some(lane => lane.id === current) ? current : snapshot.lanes[0]?.id ?? "");
        setError("");
        setNotice(snapshot.editing.enabled && window.tunemovesNative ? "Project ready. Edits use the desktop project history; save from the File menu." : "Read-only snapshot. Open a project in the desktop app to edit and render.");
        return true;
      } catch (reason) { setError(reason instanceof Error ? reason.message : "Invalid snapshot."); return false; }
    };
    window.tunemovesStatus = value => {
      try {
        const status = nativeStatus(value);
        if (status.request_id === pendingRef.current) { pendingRef.current = null; setPending(null); }
        if (status.ok) { setError(""); setNotice(status.message); }
        else setError(status.message);
        return true;
      } catch { return false; }
    };
    window.tunemovesLoadAudio = value => {
      try {
        if (!window.tunemovesNative) throw new Error("Rendered audio requires the desktop bridge.");
        const render = renderedAudio(value, projectRef.current);
        setAudio({ url: render.url, name: render.name, source: "render", revision: render.revision });
        setError(""); setNotice(`Rendered revision ${render.revision}. Playback starts at project time zero.`); return true;
      } catch (reason) { setError(reason instanceof Error ? reason.message : "Invalid rendered audio."); return false; }
    };
    if (initialSnapshot !== undefined) { window.tunemovesLoadProject(initialSnapshot); initialSnapshot = undefined; }
    return () => { window.removeEventListener("tunemoves-native-ready", nativeReady); delete window.tunemovesLoadProject; delete window.tunemovesStatus; delete window.tunemovesLoadAudio; };
  }, []);
  useEffect(() => () => { if (audio?.source === "local") URL.revokeObjectURL(audio.url); }, [audio]);
  function send(command: ProjectCommand) {
    const port = window.tunemovesNative, current = projectRef.current;
    if (!port || !current.editing.enabled || !current.session_id || pendingRef.current) return;
    const requestId = crypto.randomUUID();
    const envelope: CommandEnvelope = { request_id: requestId, project_id: current.project_id, session_id: current.session_id, expected_revision: current.revision, command };
    let payload: string;
    try { payload = commandPayload(envelope); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "The project command is too large."); return; }
    pendingRef.current = requestId; setPending(requestId); setError("");
    try { port.command(payload); }
    catch (reason) { pendingRef.current = null; setPending(null); setError(reason instanceof Error ? reason.message : "The native command could not be sent."); }
  }
  async function openSnapshot(file: File | undefined) {
    if (!file || window.tunemovesNative) return;
    if (file.size > 16 * 1024 * 1024) { setError("Snapshot exceeds the 16 MiB preview limit."); return; }
    try { window.tunemovesLoadProject?.(JSON.parse(await file.text())); }
    catch { setError("Cannot read this timeline snapshot JSON. Export a snapshot using TuneMoves first."); }
  }
  function saveSnapshot() {
    const { session_id: _session, automation_targets: _targets, ...snapshot } = project;
    const exportData = { ...snapshot, editing: { enabled: false, can_undo: false, can_redo: false },
      lanes: snapshot.lanes.map(track => track.audio_track ? { ...track,
        audio_clips: track.audio_clips?.map(({ edit, ...block }) => ({ ...block, ...edit })),
      } : track),
    };
    const url = URL.createObjectURL(new Blob([JSON.stringify(exportData, null, 2) + "\n"], { type: "application/json" }));
    const a = document.createElement("a"); a.href = url; a.download = "tunemoves-timeline.json"; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  const enabled = native && project.editing.enabled && !!project.session_id && !pending;
  const lane = project.lanes.find(item => item.id === trackId);
  const picked = lane?.content.items.find(item => selection?.trackId === lane.id && item.id === selection.noteId);
  const note = picked && editableNote(picked) ? picked : undefined;
  const affected = (note ? [note] : lane?.content.items.filter(editableNote) ?? []).map(item => ({ track_id: lane!.id, note_id: item.id }));
  function editFromTimeline(track: ProjectLane, edited: TimelineNote, kind: TimelineNoteEditKind) {
    const original = track.content.items.find(item => item.id === edited.id);
    if (enabled && original && editableNote(original)) send(timelineEditCommand(projectRef.current, track.id, original, edited, kind));
  }
  const clip = lane?.audio_clips?.find(item => item.id === clipId) ?? lane?.audio_clips?.[0];
  const automationCurve = project.automation.curves.find(item => item.id === automationId);
  const nativeAutomation = !!(native && project.editing.enabled && project.session_id);
  function tickAtPlayhead() {
    const time = playhead.current;
    if (!Number.isFinite(time) || time < 0 || time > 604800) {
      setError("The playhead must be within the seven-day project timeline.");
      return undefined;
    }
    const tick = secondsToTick(time, projectRef.current);
    if (!Number.isSafeInteger(tick) || tick < 0) {
      setError("The playhead does not resolve to a supported score tick.");
      return undefined;
    }
    return tick;
  }
  const projectRate = project.sample_rate ?? 48000;
  const timelineLength = Math.max(project.duration_seconds + 2, project.sections.at(-1)?.end ?? 0,
    (automationCurve?.points.at(-1)?.sample ?? 0) / projectRate, 8);
  const sectionLoops = audio?.source === "render" && audio.revision === project.revision ?
    project.sections.filter(section => section.playable).map(section => ({
      id: section.id, label: section.name, startSample: section.start_sample, endSample: section.end_sample,
      sampleRate: section.sample_rate,
    })) : [];
  const axis = audio && mediaLength?.url === audio.url ? mediaLength.seconds : timelineLength;
  const lanes: TimelineLane[] = project.lanes.map(track => track.audio_track ? {
    id: track.id, title: track.title, kind: "audio",
    meta: `${track.audio_clips?.length ?? 0} audio ${track.audio_clips?.length === 1 ? "clip" : "clips"}${track.mixer.mute ? " · muted" : ""}${track.mixer.solo ? " · solo" : ""}`,
    content: { type: "custom", node: <AudioClipLane key={`${project.session_id}:${axis}`}
      lane={track} project={project} enabled={enabled} interactive={native && project.editing.enabled}
      duration={axis} dropTrack={dropTrack} setDropTrack={setDropTrack} selected={track.id === lane?.id ? clip?.id : undefined}
      select={id => { setTrackId(track.id); chooseClip(id); setSelection(null); }} send={send} /> },
  } : ({ ...track,
    meta: `${track.content.items.length} notes${track.mixer.mute ? " · muted" : ""}${track.mixer.solo ? " · solo" : ""}`,
    content: { ...track.content, valueScale: "midi", editable: enabled,
      selectedId: selection?.trackId === track.id ? selection.noteId : null,
      onSelect: id => { setTrackId(track.id); chooseClip(""); setSelection({ trackId: track.id, noteId: id }); },
      onEdit: (item, kind) => editFromTimeline(track, item, kind),
    },
  }));
  if (automationCurve) lanes.unshift({
    id: "tunemoves:mix-automation", title: "Mix automation", kind: "mix automation", height: 64,
    meta: automationCurve.title,
    content: { type: "curve", points: curvePoints(automationCurve, projectRate, axis), colour: "#7ee1c5" },
  });
  if (project.sections.length) lanes.unshift({
    id: "tunemoves:arrangement-sections", title: "Sections", kind: "sections", height: 40,
    meta: `${project.sections.length} named ranges`,
    content: { type: "blocks", items: project.sections.map(section => ({
      start: section.start, end: section.end, label: section.name,
      title: `${section.name} · ticks ${section.start_tick}–${section.end_tick}`,
    })) },
  });
  const count = project.lanes.reduce((sum, item) => sum + item.content.items.length, 0);
  return <div className="app-shell">
    <header className="app-header"><div className="brand"><span className="brand-mark" aria-hidden="true"><i/><i/><i/><i/></span><div><strong>TuneMoves</strong><span>PART OF DANCEFLOW</span></div></div><span className="stage"><span/>{native ? "Desktop composition" : "Read-only browser preview"}</span></header>
    <main>
      <section className="workspace-heading"><div><p className="eyebrow">COMPOSITION WORKSPACE</p><h1>{project.title || "Untitled"}</h1><p className="subtitle">Shape a phrase. Find its sound. Keep the performance.</p></div>
        <div className="toolbar"><button disabled={native} title={native ? "Use the desktop File menu to open a musical project." : "Open exported display data"} onClick={() => jsonInput.current?.click()}>Open snapshot</button><button onClick={saveSnapshot}>Save snapshot</button><button onClick={() => audioInput.current?.click()}>Open audio</button></div></section>
      <input ref={jsonInput} type="file" accept=".json,application/json" hidden onChange={event => { void openSnapshot(event.target.files?.[0]); event.target.value = ""; }} />
      <input ref={audioInput} type="file" accept="audio/*,.wav,.flac,.mp3,.ogg,.m4a" hidden onChange={event => { const file = event.target.files?.[0]; if (file) { setAudio({ url: URL.createObjectURL(file), name: file.name, source: "local" }); setError(""); setNotice("Local audio audition. This file is not synchronized to the score or saved in the project."); } event.target.value = ""; }} />
      <section className="project-stats" aria-label="Project summary"><div><span>TRACKS</span><strong>{project.lanes.length.toString().padStart(2, "0")}</strong></div><div><span>NOTES</span><strong>{count}</strong></div><div><span>LENGTH</span><strong>{project.duration_seconds.toFixed(2)}<small> seconds</small></strong></div><div><span>REVISION</span><strong>{project.revision}{pending && <small> · applying…</small>}</strong></div></section>
      {error && <div role="alert" className="error">{error}</div>}
      <section className="edit-toolbar" aria-label="Composition actions">
        <div className="toolbar"><button disabled={!enabled || !project.editing.can_undo} onClick={() => send({ type: "undo" })}>Undo</button><button disabled={!enabled || !project.editing.can_redo} onClick={() => send({ type: "redo" })}>Redo</button></div>
        <label>Active track <select value={trackId} onChange={event => { setTrackId(event.target.value); setSelection(null); chooseClip(""); }}>{!project.lanes.length && <option value="">No tracks</option>}{project.lanes.map(track => <option key={track.id} value={track.id}>{track.title}</option>)}</select></label>
        <form className="inline-form" onSubmit={event => { event.preventDefault(); if (newTrackName.trim()) send({ type: "add_track", name: newTrackName.trim() }); }}><input aria-label="New track name" maxLength={512} value={newTrackName} onChange={event => setNewTrackName(event.target.value)} disabled={!enabled}/><button disabled={!enabled} type="submit">Add MIDI track</button><button type="button" disabled={!enabled} onClick={() => send({ type: "add_audio_track", name: newTrackName.trim() || "New audio track" })}>Add audio track</button></form>
      </section>
      <section className="timeline-card" aria-label="Musical timeline">
        <div className="timeline-card-heading"><div><span className="eyebrow">ARRANGEMENT</span><h2>Your next idea starts here</h2></div><span className="view-label">{enabled ? lane?.audio_track ? "Drag clip or trim its edges" : "Select · move · resize · pitch" : pending ? "Applying project command…" : "Read-only timeline"}</span></div>
        <MixAutomationControls key={project.session_id ?? project.project_id}
          curves={project.automation.curves} targets={nativeAutomation ? project.automation_targets : []}
          currentId={automationId} omitted={project.automation.omitted}
          curve={automationCurve} select={setAutomationId} sampleRate={projectRate} duration={axis}
          editEnabled={enabled} editPoint={nativeAutomation
            ? (curveId, tick) => send({type: "open_mix_automation", curve_id: curveId, tick}) : undefined}
          draftPoint={nativeAutomation
            ? (curveId, tick) => send({type: "draft_mix_automation_point", curve_id: curveId, tick}) : undefined}
          movePoint={nativeAutomation
            ? (curveId, tick, destination) => send({type: "draft_move_mix_automation_point", curve_id: curveId,
                tick, destination_tick: destination}) : undefined}
          removePoint={nativeAutomation
            ? (curveId, tick) => send({type: "draft_remove_mix_automation_point", curve_id: curveId, tick}) : undefined}
          playheadTick={audio?.source === "local" ? undefined : tickAtPlayhead} />
        <div className="timeline-viewport"><TimelineSequence key={project.project_id} audioSrc={audio?.url ?? ""} lanes={lanes} grid={project.grid} duration={timelineLength} loops={sectionLoops}
          onTimeChange={seconds => { playhead.current = seconds; }}
          onDurationChange={seconds => { if (audio) setMediaLength({ url: audio.url, seconds }); }} title={project.title}
          subtitle={audio ? `${audio.source === "render" ? `Project render · revision ${audio.revision}` : "Unaligned local audition"}: ${audio.name}` : "Use the desktop Render menu to hear the score, or open local audio for audition."}
          labelWidth={170} laneControls wheelNavigation followPlayheadByDefault={false} onPlaybackError={() => setError(audio ? "This audio could not be played. Try rendering or opening a PCM WAV file." : "Render the project from the desktop menu, or open a local audio file first.")} /></div>
        {!lane?.audio_track && <div className="transform-toolbar"><span>{note ? "Selected note" : "Active track notes"}</span><button disabled={!enabled || !affected.length} onClick={() => send({ type: "transpose", selection: affected, semitones: -1 })}>−1 semitone</button><button disabled={!enabled || !affected.length} onClick={() => send({ type: "transpose", selection: affected, semitones: 1 })}>+1 semitone</button><label>Grid <select value={gridBeats} onChange={event => setGridBeats(event.target.value)}><option value="1">Quarter note</option><option value="0.5">Eighth note</option><option value="0.25">Sixteenth note</option><option value="0.3333333333333333">Eighth triplet</option></select></label><button disabled={!enabled || !affected.length} onClick={() => send({ type: "quantize", selection: affected, grid_ticks: Math.max(1, Math.round(Number(gridBeats) * project.ticks_per_beat)), mode: "both" })}>Quantize</button>{note && <button onClick={() => setSelection(null)}>Clear selection</button>}</div>}
      </section>
      <p className="notice" role="status">{notice}</p>
      <div className="inspector-grid">{lane?.audio_track ? <ClipInspector key={`clip:${project.session_id}:${project.revision}:${trackId}:${clip?.id}`} project={project} lane={lane} clip={clip} enabled={enabled} select={chooseClip} send={send} error={setError}/> : <NoteInspector key={`note:${project.project_id}:${project.revision}:${trackId}:${note?.id ?? "new"}`} project={project} lane={lane} note={note} enabled={enabled} send={send} error={setError}/>}<TrackInspector key={`track:${project.project_id}:${project.revision}:${trackId}`} lane={lane} enabled={enabled} send={send}/></div>
      <section className="tempo-panel inspector"><div><p className="eyebrow">TEMPO MAP</p><h2>{project.tempo_changes.length} tempo {project.tempo_changes.length === 1 ? "point" : "points"}</h2><p className="panel-help">Insert or replace a tempo at a quarter-note beat. The score keeps its tick positions.</p></div><form className="inline-form" onSubmit={event => { event.preventDefault(); const bpm = Number(tempo), beat = Number(tempoBeat); if (!tempo.trim() || !tempoBeat.trim() || !Number.isFinite(bpm) || bpm <= 0 || !Number.isFinite(beat) || beat < 0) { setError("Enter a positive tempo and a nonnegative beat."); return; } send({ type: "set_tempo", tick: Math.round(beat * project.ticks_per_beat), bpm }); }}><label>At beat <input type="number" min="0" step="any" value={tempoBeat} onChange={event => setTempoBeat(event.target.value)} disabled={!enabled}/></label><label>BPM <input type="number" min="1" step="any" value={tempo} onChange={event => setTempo(event.target.value)} disabled={!enabled}/></label><button disabled={!enabled}>Set tempo</button></form></section>
      <p className="panel-help">Arrow keys on a focused note move time or pitch; Shift makes horizontal steps finer. Saves, MIDI import/export, instruments and offline rendering use the desktop menus. Playback auditions an audio file; it is not a live instrument engine.</p>
    </main><footer className="app-footer"><span>TuneMoves · 0.2 composition milestone</span><span>Local files stay on this device</span></footer>
  </div>;
}
createRoot(document.getElementById("root")!).render(<App />);
