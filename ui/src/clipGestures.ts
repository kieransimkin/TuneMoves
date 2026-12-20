import { secondsToTick, type ProjectCommand } from "./commands.ts";
import type { AudioClipBlock, ClipEditData, ProjectSnapshot } from "./snapshot";

export type ClipGesture = "move" | "start" | "end";
type Clock = Pick<ProjectSnapshot, "ticks_per_beat" | "tempo_changes">;
type ClipChange = Partial<Pick<ClipEditData, "start_tick" | "source_start" | "source_end" | "fade_in" | "fade_out">>;
const lastSecond = 604800;
function clamp(n: number, low: number, high: number) { return Math.min(high, Math.max(low, n)); }

function tickSeconds(tick: number, clock: Clock): number {
  let elapsed = 0;
  for (let i = 0; i < clock.tempo_changes.length; i += 1) {
    const tempo = clock.tempo_changes[i], next = clock.tempo_changes[i + 1];
    const end = Math.min(tick, next?.tick ?? tick);
    elapsed += (end - tempo.tick) * tempo.microseconds_per_beat / 1_000_000 / clock.ticks_per_beat;
    if (end === tick) break;
  }
  return elapsed;
}

function boundedTick(seconds: number, min: number, max: number, clock: Clock): number | null {
  const floor = secondsToTick(min, clock), ceil = secondsToTick(max, clock);
  const low = tickSeconds(floor, clock) + 1e-9 < min ? floor + 1 : floor;
  const high = tickSeconds(ceil, clock) - 1e-9 > max ? ceil - 1 : ceil;
  return high < low ? null : clamp(secondsToTick(clamp(seconds, min, max), clock), low, high);
}

/** Score ticks place a clip; source samples trim it without stretching. */
export function clipGesture(clock: Clock, clip: AudioClipBlock, kind: ClipGesture, seconds: number):
  { start: number; end: number; changes: ClipChange } | null {
  const edit = clip.edit;
  if (!edit || !Number.isFinite(seconds) || seconds === 0) return null;
  const rate = edit.sample_rate, frames = edit.source_end - edit.source_start;
  const changes: ClipChange = {};
  let start = clip.start, first = edit.source_start, last = edit.source_end;
  if (kind === "move") {
    const tick = boundedTick(start + seconds, 0, lastSecond - frames / rate, clock);
    if (tick === null || tick === edit.start_tick) return null;
    changes.start_tick = tick;
    start = tickSeconds(tick, clock);
  } else if (kind === "start") {
    const tick = boundedTick(start + seconds, Math.max(0, start - first / rate),
      start + (frames - 1) / rate, clock);
    if (tick === null || tick === edit.start_tick) return null;
    const time = tickSeconds(tick, clock);
    first = clamp(first + Math.round((time - start) * rate), 0, last - 1);
    if (first === edit.source_start) return null;
    start = time;
    changes.start_tick = tick;
    changes.source_start = first;
  } else {
    last = clamp(last + Math.round(seconds * rate), first + 1,
      Math.min(edit.source_frames, first + Math.floor((lastSecond - start) * rate + 1e-6)));
    if (last === edit.source_end) return null;
    changes.source_end = last;
  }
  const remaining = last - first, fades = edit.fade_in + edit.fade_out;
  if (fades > remaining) {
    changes.fade_in = Math.floor(edit.fade_in * remaining / fades);
    changes.fade_out = remaining - changes.fade_in;
  }
  return { start, end: start + remaining / rate, changes };
}

export function gestureCommand(trackId: string, clipId: string, preview: NonNullable<ReturnType<typeof clipGesture>>): ProjectCommand {
  return { type: "update_audio_clip", track_id: trackId, clip_id: clipId, changes: preview.changes };
}
