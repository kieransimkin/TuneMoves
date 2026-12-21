import type { AudioClipBlock, ClipEditData, ProjectSnapshot, EditableNoteItem, SampleAnchor } from "./snapshot";

export type NoteReference = { track_id: string; note_id: string };
export type NoteChanges = Partial<Pick<EditableNoteItem, "start_tick" | "end_tick" | "pitch" | "velocity" | "release_velocity" | "channel">>;
export type ClipChanges = Partial<Omit<ClipEditData, "sample_rate" | "source_frames" | "sample_anchor" | "project_sample"> &
  { label: string; sample_anchor: SampleAnchor | null }>;
export type ProjectCommand =
  | { type: "undo" | "redo" }
  | { type: "add_track" | "add_audio_track"; name: string }
  | { type: "rename_track"; track_id: string; name: string }
  | { type: "remove_track"; track_id: string }
  | { type: "split_track_channels"; track_id: string }
  | { type: "add_note"; track_id: string; start_tick: number; end_tick: number; pitch: number; velocity: number; channel: number }
  | { type: "update_note"; track_id: string; note_id: string; changes: NoteChanges }
  | { type: "delete_note"; track_id: string; note_id: string }
  | { type: "transpose"; selection: NoteReference[]; semitones: number }
  | { type: "quantize"; selection: NoteReference[]; grid_ticks: number; mode: "start" | "both" }
  | { type: "set_tempo"; tick: number; bpm: number }
  | { type: "update_audio_clip"; track_id: string; clip_id: string; changes: ClipChanges }
  | { type: "move_audio_clip"; track_id: string; clip_id: string; target_track_id: string;
      start_tick?: number; sample_anchor?: SampleAnchor | null }
  | { type: "remove_audio_clip"; track_id: string; clip_id: string }
  | { type: "set_mixer"; track_id: string; gain_db?: number; mute?: boolean; solo?: boolean }
  | { type: "open_mix_automation" | "draft_mix_automation_point" | "draft_remove_mix_automation_point";
      curve_id: string; tick: number }
  | { type: "draft_move_mix_automation_point"; curve_id: string; tick: number; destination_tick: number };
export interface CommandEnvelope { request_id: string; project_id: string; session_id: string; expected_revision: number; command: ProjectCommand }
export function commandPayload(envelope: CommandEnvelope): string {
  if (!envelope.session_id) throw new Error("Editing requires the current native project session.");
  const payload = JSON.stringify(envelope);
  if (new TextEncoder().encode(payload).byteLength > 128 * 1024) {
    throw new Error("This edit exceeds the desktop command size limit. Select a smaller set of notes.");
  }
  return payload;
}
export interface NativeCommandPort { command: (payload: string) => unknown }
export interface NativeStatus { request_id: string; ok: boolean; message: string }
export interface RenderedAudio { project_id: string; session_id: string; revision: number; url: string; name: string; duration_seconds: number }

declare global {
  interface Window {
    tunemovesNative?: NativeCommandPort;
    tunemovesLoadProject?: (value: unknown) => boolean;
    tunemovesStatus?: (value: unknown) => boolean;
    tunemovesLoadAudio?: (value: unknown) => boolean;
  }
}
/** Piecewise inversion of the exact MIDI tempo map; quarter-note ticks remain authoritative. */
export function secondsToTick(seconds: number, project: Pick<ProjectSnapshot, "ticks_per_beat" | "tempo_changes">): number {
  if (!Number.isFinite(seconds) || seconds < 0) throw new Error("Invalid note time.");
  let elapsed = 0;
  const changes = project.tempo_changes;
  for (let index = 0; index < changes.length; index += 1) {
    const tempo = changes[index];
    const secondsPerTick = tempo.microseconds_per_beat / 1_000_000 / project.ticks_per_beat;
    const next = changes[index + 1];
    const segment = next ? (next.tick - tempo.tick) * secondsPerTick : Infinity;
    if (seconds <= elapsed + segment) return Math.round(tempo.tick + (seconds - elapsed) / secondsPerTick);
    elapsed += segment;
  }
  throw new Error("The project needs a tempo map.");
}
export function timelineEditCommand(project: ProjectSnapshot, trackId: string, original: EditableNoteItem,
  changed: { start: number; end?: number; value: number }, kind: "move" | "start" | "end" | "pitch"): ProjectCommand {
  let start = original.start_tick, end = original.end_tick;
  if (kind === "move") {
    start = secondsToTick(changed.start, project);
    end = start + original.end_tick - original.start_tick;
  } else if (kind === "start") start = Math.min(end - 1, secondsToTick(changed.start, project));
  else if (kind === "end") end = Math.max(start + 1, secondsToTick(changed.end ?? original.end, project));
  return { type: "update_note", track_id: trackId, note_id: original.id,
    changes: { start_tick: start, end_tick: end, pitch: Math.max(0, Math.min(127, Math.round(changed.value))) } };
}
export function clipEditCommand(project: ProjectSnapshot, trackId: string, clip: AudioClipBlock,
  fields: { beat: string; first: string; last: string; fadeIn: string; fadeOut: string; gain: string; label: string;
    timebase?: "beats" | "samples"; sample?: string }): ProjectCommand | null {
  const current = clip.edit;
  if (!current) throw new Error("Clip editing needs the original project's source bounds.");
  const sampleMode = fields.timebase === "samples";
  const numbers = [sampleMode ? fields.sample ?? "" : fields.beat, fields.first, fields.last, fields.fadeIn, fields.fadeOut, fields.gain];
  if (numbers.some(value => !value.trim() || !Number.isFinite(Number(value)))) throw new Error("Enter a number in every clip field.");
  const [start, first, last, fadeIn, fadeOut, gain] = numbers.map(Number);
  if (![first, last, fadeIn, fadeOut].every(Number.isSafeInteger) || first < 0 || last <= first || last > current.source_frames) {
    throw new Error("Choose a nonempty sample range within the source WAV.");
  }
  if (fadeIn < 0 || fadeOut < 0 || fadeIn + fadeOut > last - first) throw new Error("The fades must fit without overlapping inside the trimmed clip.");
  if (gain < -96 || gain > 12) throw new Error("Use a clip gain between -96 and 12 dB.");
  const label = fields.label.trim();
  if (!label || label.length > 512) throw new Error("Use a nonempty clip label of at most 512 characters.");
  const next: ClipChanges = { source_start: first, source_end: last, fade_in: fadeIn, fade_out: fadeOut, gain_db: gain, label };
  const latestSeconds = 604800 - (last - first) / current.sample_rate;
  if (sampleMode) {
    const rate = current.sample_anchor?.sample_rate ?? project.sample_rate ?? 48000;
    if (start < 0 || !Number.isSafeInteger(start)) throw new Error("Clip start must be a nonnegative sample number.");
    if (start / rate > latestSeconds) throw new Error("The edited clip must end within seven days.");
    if (current.sample_anchor?.sample !== start || current.sample_anchor?.sample_rate !== rate) {
      next.sample_anchor = { sample: start, sample_rate: rate };
    }
  } else {
    const startTick = Math.round(start * project.ticks_per_beat);
    if (start < 0 || !Number.isSafeInteger(startTick)) throw new Error("Clip start must be a nonnegative beat.");
    if (startTick >= secondsToTick(latestSeconds, project)) throw new Error("The edited clip must end within seven days.");
    next.start_tick = startTick;
    if (current.sample_anchor) next.sample_anchor = null;
  }
  if (Object.entries(next).every(([key, value]) => key === "label" ? value === clip.label : value === current[key as keyof typeof current])) return null;
  return { type: "update_audio_clip", track_id: trackId, clip_id: clip.id, changes: next };
}
export function nativeStatus(value: unknown): NativeStatus {
  if (!value || typeof value !== "object") throw new Error("Invalid command status.");
  const data = value as Record<string, unknown>;
  if (typeof data.request_id !== "string" || typeof data.ok !== "boolean" || typeof data.message !== "string") throw new Error("Invalid command status.");
  return { request_id: data.request_id, ok: data.ok, message: data.message.slice(0, 4000) };
}
export function renderedAudio(value: unknown, project: ProjectSnapshot): RenderedAudio {
  if (!value || typeof value !== "object") throw new Error("Invalid rendered audio.");
  const data = value as Record<string, unknown>;
  if (!project.session_id || data.session_id !== project.session_id || data.project_id !== project.project_id || data.revision !== project.revision) throw new Error("This render belongs to an older project revision or session. Render the current project again.");
  if (typeof data.url !== "string" || typeof data.name !== "string" || typeof data.duration_seconds !== "number" || !Number.isFinite(data.duration_seconds) || data.duration_seconds <= 0) throw new Error("Invalid rendered audio.");
  const url = new URL(data.url);
  if (url.protocol !== "file:" || url.hostname !== "" || url.search || url.hash) throw new Error("Rendered audio must use a native local file URL.");
  return { project_id: project.project_id, session_id: project.session_id, revision: project.revision, url: data.url, name: data.name.slice(0, 512), duration_seconds: data.duration_seconds };
}
