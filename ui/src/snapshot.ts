import type { MixAutomationCurve, MixAutomationTarget } from "./automation";

export interface NoteItem {
  start: number; end: number; value: number; label?: string;
  id?: string; start_tick?: number; end_tick?: number; pitch?: number;
  velocity?: number; release_velocity?: number; channel?: number;
}
export interface EditableNoteItem extends NoteItem {
  id: string; start_tick: number; end_tick: number; pitch: number;
  velocity: number; release_velocity: number; channel: number;
}
export interface TempoChange { tick: number; microseconds_per_beat: number }
export interface SampleAnchor { sample: number; sample_rate: number }
export interface ClipEditData {
  sample_anchor?: SampleAnchor;
  project_sample?: number;
  start_tick: number; source_start: number; source_end: number; source_frames: number;
  sample_rate: number; fade_in: number; fade_out: number; gain_db: number;
}
export interface AudioClipBlock { id: string; start: number; end: number; label: string; edit?: ClipEditData }
export interface ProjectLane {
  id: string; title: string; kind: "midi";
  content: { type: "notes"; items: NoteItem[] };
  instrument: { kind: string } | null;
  audio_track?: boolean;
  audio_clips?: AudioClipBlock[];
  mixer: { gain_db: number; mute: boolean; solo: boolean };
}
export interface ProjectSection {
  id: string; name: string; start: number; end: number;
  start_tick: number; end_tick: number; start_sample: number; end_sample: number;
  sample_rate: number; playable: boolean;
}
export interface ProjectSnapshot {
  schema_version: 1; project_id: string; revision: number; title: string; session_id?: string;
  duration_seconds: number; ticks_per_beat: number; tempo_changes: TempoChange[]; sample_rate?: number;
  editing: { enabled: boolean; can_undo: boolean; can_redo: boolean };
  lanes: ProjectLane[];
  sections: ProjectSection[];
  automation: { curves: MixAutomationCurve[]; omitted: number };
  automation_targets: MixAutomationTarget[];
  grid: { time: number; label?: string; emphasis?: boolean }[];
}
function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Expected a JSON object.");
  return value as Record<string, unknown>;
}
function text(value: unknown, name: string): string {
  if (typeof value !== "string" || value.length > 512) throw new Error(`${name} must be text of at most 512 characters.`);
  return value;
}
function number(value: unknown, name: string): number {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) throw new Error(`${name} must be a finite nonnegative number.`);
  return value;
}
function integer(value: unknown, name: string, min = 0, max = Number.MAX_SAFE_INTEGER): number {
  const result = number(value, name);
  if (!Number.isSafeInteger(result) || result < min || result > max) throw new Error(`Invalid ${name}.`);
  return result;
}
function bool(value: unknown, name: string): boolean {
  if (typeof value !== "boolean") throw new Error(`Invalid ${name}.`);
  return value;
}
function array(value: unknown, limit: number, name: string): unknown[] {
  if (!Array.isArray(value) || value.length > limit) throw new Error(`${name} exceeds the workspace limit or is not an array.`);
  return value;
}
export function editableNote(note: NoteItem): note is EditableNoteItem {
  return typeof note.id === "string" && note.start_tick !== undefined && note.end_tick !== undefined &&
    note.pitch !== undefined && note.velocity !== undefined && note.release_velocity !== undefined && note.channel !== undefined;
}
/** Validate display/command metadata, without accepting executable content or loading asset paths. */
export function validateSnapshot(value: unknown): ProjectSnapshot {
  const data = record(value);
  if (data.schema_version !== 1) throw new Error("Unsupported timeline snapshot version.");
  const revision = integer(data.revision, "revision");
  const projectId = text(data.project_id, "project_id");
  if (!projectId) throw new Error("A project ID is required.");
  const sessionId = data.session_id === undefined ? undefined : text(data.session_id, "session_id");
  if (sessionId !== undefined && !/^[0-9a-f]{32}$/.test(sessionId)) throw new Error("Invalid native session ID.");
  const duration = number(data.duration_seconds, "duration_seconds");
  if (duration > 604800) throw new Error("The workspace supports projects up to seven days long.");
  const editingData = data.editing === undefined ? {} : record(data.editing);
  const editing = {
    enabled: editingData.enabled === undefined ? false : bool(editingData.enabled, "editing enabled"),
    can_undo: editingData.can_undo === undefined ? false : bool(editingData.can_undo, "undo state"),
    can_redo: editingData.can_redo === undefined ? false : bool(editingData.can_redo, "redo state"),
  };
  if (editing.enabled && (data.ticks_per_beat === undefined || data.tempo_changes === undefined)) throw new Error("Editable snapshots need the score clock.");
  const ticksPerBeat = integer(data.ticks_per_beat ?? 480, "ticks_per_beat", 1, 32767);
  let lastTick = -1;
  const tempos = array(data.tempo_changes ?? [{ tick: 0, microseconds_per_beat: 500000 }], 20000, "tempo map").map(entry => {
    const tempo = record(entry);
    const tick = integer(tempo.tick, "tempo tick");
    if (tick <= lastTick) throw new Error("Tempo changes must be unique and ordered.");
    lastTick = tick;
    return { tick, microseconds_per_beat: integer(tempo.microseconds_per_beat, "tempo", 1, 16777215) };
  });
  if (!tempos.length || tempos[0].tick !== 0) throw new Error("The tempo map must start at tick zero.");
  const seen = new Set<string>(); let notes = 0;
  const lanes = array(data.lanes, 256, "lanes").map((entry): ProjectLane => {
    const lane = record(entry); const id = text(lane.id, "lane id");
    if (!id || seen.has(id)) throw new Error("Lane IDs must be unique and nonempty.");
    seen.add(id);
    const content = record(lane.content);
    if (lane.kind !== "midi" || content.type !== "notes") throw new Error("This workspace accepts MIDI note lanes only.");
    const noteIds = new Set<string>();
    const items = array(content.items, 100000, "notes").map((entry): NoteItem => {
      const item = record(entry); const start = number(item.start, "note start"), end = number(item.end, "note end");
      const pitch = integer(item.value, "note pitch", 0, 127);
      if (end < start || end > 604800) throw new Error("Invalid note time range.");
      const result: NoteItem = { start, end, value: pitch, ...(item.label === undefined ? {} : { label: text(item.label, "note label") }) };
      if (item.id !== undefined || editing.enabled) {
        const noteId = text(item.id, "note id");
        if (!/^note:\d+:\d+$/.test(noteId) || noteIds.has(noteId)) throw new Error("Invalid or duplicate revision-scoped note ID.");
        noteIds.add(noteId);
        const startTick = integer(item.start_tick, "start tick"), endTick = integer(item.end_tick, "end tick");
        if (endTick < startTick) throw new Error("Invalid note tick duration.");
        const midiPitch = integer(item.pitch, "MIDI pitch", 0, 127);
        if (midiPitch !== pitch) throw new Error("Note pitch metadata differs from its display value.");
        Object.assign(result, { id: noteId, start_tick: startTick, end_tick: endTick, pitch: midiPitch,
          velocity: integer(item.velocity, "velocity", 1, 127), release_velocity: integer(item.release_velocity, "release velocity", 0, 127), channel: integer(item.channel, "channel", 0, 15) });
      }
      return result;
    });
    notes += items.length; if (notes > 100000) throw new Error("The workspace supports at most 100,000 notes.");
    const clipIds = new Set<string>();
    const clips = array(lane.audio_clips ?? [], 10000, "audio clips").map(entry => {
      const clip = record(entry);
      const id = text(clip.id, "audio clip ID");
      const start = number(clip.start, "audio clip start"), end = number(clip.end, "audio clip end");
      if (!id || clipIds.has(id) || end <= start || end > 604800) throw new Error("Invalid audio clip block.");
      clipIds.add(id);
      let edit: ClipEditData | undefined;
      if (clip.source_frames !== undefined) {
        const length = integer(clip.source_frames, "source WAV length", 1, 2147483625);
        const first = integer(clip.source_start, "source in", 0, length - 1);
        const last = integer(clip.source_end, "source out", first + 1, length);
        const fadeIn = integer(clip.fade_in, "fade in", 0, last - first);
        const fadeOut = integer(clip.fade_out, "fade out", 0, last - first - fadeIn);
        const gain = clip.gain_db;
        if (typeof gain !== "number" || !Number.isFinite(gain) || gain < -96 || gain > 12) throw new Error("Invalid clip gain.");
        let anchor: SampleAnchor | undefined;
        if (clip.sample_anchor !== undefined) {
          const raw = record(clip.sample_anchor);
          const rate = integer(raw.sample_rate, "anchor sample rate", 8000, 384000);
          anchor = { sample: integer(raw.sample, "anchor sample", 0, 604800 * rate), sample_rate: rate };
          if (Math.abs(anchor.sample / rate - start) > 1e-7) throw new Error("Audio clip anchor does not match its display time.");
        }
        edit = { start_tick: integer(clip.start_tick, "clip start tick"), source_frames: length,
          ...(anchor ? { sample_anchor: anchor } : {}),
          ...(clip.project_sample === undefined ? {} : { project_sample: integer(clip.project_sample, "project start sample") }),
          sample_rate: integer(clip.sample_rate, "clip sample rate", 8000, 384000), source_start: first,
          source_end: last, fade_in: fadeIn, fade_out: fadeOut, gain_db: gain };
      }
      return { id, start, end, label: clip.label === undefined ? "Audio" : text(clip.label, "audio clip label"), ...(edit ? { edit } : {}) };
    });
    const audioTrack = clips.length > 0 || (lane.audio_track === undefined ? false : bool(lane.audio_track, "audio track"));
    if (audioTrack && items.length) throw new Error("Audio clips and MIDI notes must use separate lanes.");
    const instrumentData = lane.instrument == null ? null : record(lane.instrument);
    const instrument = instrumentData ? { kind: instrumentData.kind === undefined ? "unknown" : text(instrumentData.kind, "instrument kind") } : null;
    const mixerData = lane.mixer === undefined ? {} : record(lane.mixer);
    const gain = mixerData.gain_db ?? 0;
    if (typeof gain !== "number" || !Number.isFinite(gain) || gain < -96 || gain > 12) throw new Error("Invalid track gain.");
    const mixer = { gain_db: gain, mute: mixerData.mute === undefined ? false : bool(mixerData.mute, "mute"), solo: mixerData.solo === undefined ? false : bool(mixerData.solo, "solo") };
    return { id, title: text(lane.title, "lane title"), kind: "midi", content: { type: "notes", items }, instrument, mixer, ...(audioTrack ? { audio_track: true, audio_clips: clips } : {}) };
  });
  const grid = array(data.grid, 20000, "grid").map(entry => {
    const marker = record(entry); const time = number(marker.time, "grid time");
    if (time > 604800) throw new Error("Grid time exceeds the workspace limit.");
    return { time, ...(marker.label === undefined ? {} : { label: text(marker.label, "grid label") }), ...(marker.emphasis === undefined ? {} : { emphasis: bool(marker.emphasis, "grid emphasis") }) };
  });
  const sectionIds = new Set<string>();
  let previousEnd = 0;
  const sections = array(data.sections ?? [], 256, "arrangement sections").map((entry): ProjectSection => {
    const item = record(entry);
    const id = text(item.id, "section ID"), name = text(item.name, "section name");
    const start = number(item.start, "section start"), end = number(item.end, "section end");
    const startTick = integer(item.start_tick, "section start tick", 0, 2147483646);
    const endTick = integer(item.end_tick, "section end tick", startTick + 1, 2147483647);
    const startSample = integer(item.start_sample, "section start sample");
    const endSample = integer(item.end_sample, "section end sample", startSample);
    const sampleRate = integer(item.sample_rate, "section sample rate", 8000, 384000);
    const playable = bool(item.playable, "section playable");
    if (!id || !name || name.length > 160 || sectionIds.has(id) || startTick < previousEnd ||
        end <= start || end > 604800 || playable && (endSample <= startSample || sampleRate > 96000)) {
      throw new Error("Invalid arrangement section.");
    }
    previousEnd = endTick;
    sectionIds.add(id);
    return { id, name, start, end, start_tick: startTick, end_tick: endTick, start_sample: startSample,
      end_sample: endSample, sample_rate: sampleRate, playable };
  });
  const projectRate = data.sample_rate === undefined ? undefined : integer(data.sample_rate, "project sample rate", 8000, 384000);
  const automationData = data.automation === undefined ? {} : record(data.automation);
  const curveIds = new Set<string>();
  let totalPoints = 0;
  const automationCurves = array(automationData.curves ?? [], 256, "automation curves").map((entry): MixAutomationCurve => {
    const item = record(entry);
    const id = text(item.id, "automation curve ID");
    const title = text(item.title, "automation curve title");
    const { parameter } = item;
    if (!id || !title || curveIds.has(id) || !projectRate || (parameter !== "gain" && parameter !== "balance")) {
      throw new Error("Invalid automation curve.");
    }
    curveIds.add(id);
    const ordinate = (value: unknown): number => {
      const [min, max] = parameter === "gain" ? [-96, 12] : [-1, 1];
      if (typeof value !== "number" || !Number.isFinite(value) || value < min || value > max) throw new Error("Invalid automation value.");
      return value;
    };
    const initial = ordinate(item.initial);
    if (parameter === "gain" && initial !== 0) throw new Error("Gain automation offset must start from a neutral default.");
    let lastTick = -1;
    let lastSample = 0;
    const points = array(item.points, 4096, "automation points").map(raw => {
      const point = record(raw);
      const tick = integer(point.tick, "automation tick"), sample = integer(point.sample, "automation sample", lastSample, projectRate * 604800);
      if (tick <= lastTick) throw new Error("Automation ticks must be strictly increasing.");
      lastTick = tick; lastSample = sample;
      return { tick, sample, value: ordinate(point.value) };
    });
    totalPoints += points.length;
    if (!points.length || totalPoints > 16384) throw new Error("Invalid or excessive timeline automation points.");
    return { id, title, parameter, initial, disabled: bool(item.disabled, "automation route disabled"), points };
  });
  const automation = { curves: automationCurves, omitted: integer(automationData.omitted ?? 0, "omitted automation curves") };
  const targetIds = new Set<string>();
  const targets = array(data.automation_targets ?? [], 1024, "automation targets").map((entry): MixAutomationTarget => {
    const target = record(entry);
    const id = text(target.id, "automation target ID"), title = text(target.title, "automation target title");
    if (!id || !title || targetIds.has(id)) throw new Error("Invalid automation target.");
    targetIds.add(id);
    return {id, title, has_points: bool(target.has_points, "automation target has points")};
  });
  return { schema_version: 1, project_id: projectId, revision, title: text(data.title, "title"), duration_seconds: duration,
    ...(sessionId === undefined ? {} : { session_id: sessionId }),
    ticks_per_beat: ticksPerBeat, tempo_changes: tempos, editing, lanes, grid, sections, automation,
    automation_targets: editing.enabled && sessionId ? targets : [],
    ...(projectRate === undefined ? {} : { sample_rate: projectRate }) };
}
function demoLane(id: string, title: string, pitches: number[], spacing: number): ProjectLane {
  return { id, title, kind: "midi", instrument: null, mixer: { gain_db: 0, mute: false, solo: false }, content: { type: "notes", items: pitches.map((value, index) => ({ id: `note:${index * 2}:${index * 2 + 1}`, start: index * spacing,
    end: index * spacing + spacing * 0.8, value, pitch: value, velocity: 96, release_velocity: 0, channel: 0,
    start_tick: Math.round(index * spacing * 960), end_tick: Math.round((index * spacing + spacing * 0.8) * 960) })) } };
}
export const demo: ProjectSnapshot = {
  schema_version: 1, project_id: "browser-original-demo", revision: 0, title: "First phrases", duration_seconds: 8,
  ticks_per_beat: 480, tempo_changes: [{ tick: 0, microseconds_per_beat: 500000 }], editing: { enabled: false, can_undo: false, can_redo: false },
  sections: [], automation: { curves: [], omitted: 0 }, automation_targets: [],
  lanes: [demoLane("melody", "Melody", [60, 63, 67, 70, 67, 63, 62, 67], 1), demoLane("bass", "Bass", [36, 39, 34, 31], 2)],
  grid: Array.from({ length: 17 }, (_, index) => ({ time: index / 2, label: index % 4 === 0 ? String(index / 4 + 1) : "", emphasis: index % 4 === 0 })),
};
