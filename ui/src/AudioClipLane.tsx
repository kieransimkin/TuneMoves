import { useRef, useState, type KeyboardEvent, type MouseEvent, type PointerEvent } from "react";
import { clipGesture, gestureCommand, type ClipGesture } from "./clipGestures";
import type { ProjectCommand } from "./commands";
import type { AudioClipBlock, ProjectLane, ProjectSnapshot } from "./snapshot";

type Preview = NonNullable<ReturnType<typeof clipGesture>>;
interface Drag {
  pointer: number; revision: number; kind: ClipGesture; clip: AudioClipBlock; initialX: number; target: HTMLButtonElement;
}

export function AudioClipLane({ lane, project, duration, enabled, interactive, selected, select, send, dropTrack, setDropTrack }: {
  lane: ProjectLane; project: ProjectSnapshot; duration: number; enabled: boolean; interactive: boolean;
  dropTrack: string | null; setDropTrack: (id: string | null) => void;
  selected?: string; select: (id: string) => void; send: (command: ProjectCommand) => void;
}) {
  const track = useRef<HTMLDivElement>(null);
  const drag = useRef<Drag | null>(null);
  const [preview, setPreview] = useState<{ id: string; revision: number; value: Preview } | null>(null);
  const axis = Math.max(duration, 0.001);

  function stop() {
    const current = drag.current;
    drag.current = null;
    setPreview(null);
    setDropTrack(null);
    if (current?.target.hasPointerCapture(current.pointer)) current.target.releasePointerCapture(current.pointer);
  }

  function start(event: PointerEvent<HTMLButtonElement>, clip: AudioClipBlock, kind: ClipGesture) {
    if (event.button !== 0 || !event.isPrimary) return;
    event.stopPropagation();
    select(clip.id);
    const geometry = track.current?.getBoundingClientRect();
    if (!enabled || !clip.edit || !geometry?.width || drag.current) return;
    const target = event.currentTarget;
    target.setPointerCapture(event.pointerId);
    drag.current = { pointer: event.pointerId, revision: project.revision, target, clip, kind, initialX: event.clientX - geometry.left };
  }

  function delta(event: PointerEvent<HTMLButtonElement>, current: Drag) {
    const geometry = track.current?.getBoundingClientRect();
    if (!geometry?.width) return 0;
    const offset = event.clientX - geometry.left - current.initialX;
    return Math.abs(offset) < 2 ? 0 : offset * axis / geometry.width;
  }

  function dropTarget(event: PointerEvent<HTMLButtonElement>): string | null {
    const id = document.elementFromPoint(event.clientX, event.clientY)
      ?.closest<HTMLElement>("[data-tm-audio-track]")?.dataset.tmAudioTrack;
    return id && project.lanes.some(other => other.id === id && other.audio_track) ? id : null;
  }

  function move(event: PointerEvent<HTMLButtonElement>) {
    const current = drag.current;
    if (!current || current.pointer !== event.pointerId) return;
    const target = current.kind === "move" && enabled && current.revision === project.revision ? dropTarget(event) : null;
    setDropTrack(target && target !== lane.id ? target : null);
    const value = current.revision === project.revision && enabled && clipGesture(project, current.clip, current.kind, delta(event, current));
    setPreview(value ? { id: current.clip.id, revision: project.revision, value } : null);
  }

  function finish(event: PointerEvent<HTMLButtonElement>, cancelled = false) {
    const current = drag.current;
    if (!current || current.pointer !== event.pointerId) return;
    const valid = !cancelled && current.revision === project.revision && enabled;
    const target = valid && current.kind === "move" ? dropTarget(event) : lane.id;
    const value = valid && target && clipGesture(project, current.clip, current.kind, delta(event, current));
    stop();
    if (valid && target && target !== lane.id) {
      const tick = value ? value.changes.start_tick : undefined;
      const anchor = value ? value.changes.sample_anchor : undefined;
      send({ type: "move_audio_clip", track_id: lane.id, clip_id: current.clip.id, target_track_id: target,
        ...(anchor ? { sample_anchor: anchor } : tick === undefined ? {} : { start_tick: tick }) });
    } else if (value) send(gestureCommand(lane.id, current.clip.id, value));
  }

  function key(event: KeyboardEvent<HTMLButtonElement>, clip: AudioClipBlock, kind: ClipGesture) {
    if (event.key === "Escape" && drag.current) {
      event.stopPropagation(); event.preventDefault(); stop(); return;
    }
    if (!enabled || event.ctrlKey || event.metaKey || event.altKey ||
        (event.key !== "ArrowLeft" && event.key !== "ArrowRight")) return;
    event.stopPropagation(); event.preventDefault();
    select(clip.id);
    const seconds = (event.key === "ArrowLeft" ? -1 : 1) * (event.shiftKey ? 0.01 : 0.1);
    const value = clipGesture(project, clip, kind, seconds);
    if (value) send(gestureCommand(lane.id, clip.id, value));
  }

  function bind(clip: AudioClipBlock, kind: ClipGesture) {
    return {
      onPointerDown: (event: PointerEvent<HTMLButtonElement>) => start(event, clip, kind),
      onPointerMove: move, onPointerUp: finish,
      onPointerCancel: (event: PointerEvent<HTMLButtonElement>) => finish(event, true),
      onLostPointerCapture: (event: PointerEvent<HTMLButtonElement>) => finish(event, true),
      onKeyDown: (event: KeyboardEvent<HTMLButtonElement>) => key(event, clip, kind),
      onClick: (event: MouseEvent<HTMLButtonElement>) => { event.stopPropagation(); select(clip.id); },
    };
  }

  return <div ref={track} data-tm-audio-track={lane.id} className={`tm-audio-lane${dropTrack === lane.id ? " tm-drop-track" : ""}`}>
    {lane.audio_clips?.map(clip => {
      const shown = preview?.id === clip.id && preview.revision === project.revision ? preview.value : clip;
      const editable = interactive && !!clip.edit;
      return <div className={`tm-audio-block${selected === clip.id ? " tm-clip-selected" : ""}`}
        key={clip.id} style={{ left: `${shown.start / axis * 100}%`, width: `${(shown.end - shown.start) / axis * 100}%` }}>
        {editable && <button type="button" className="tm-trim" aria-label={`Trim start of ${clip.label}`} title="Trim start (arrow keys; Shift for fine steps)" {...bind(clip, "start")} />}
        <button type="button" className="tm-clip-body" aria-pressed={selected === clip.id}
          aria-label={editable ? `Move ${clip.label}` : `Select ${clip.label}`} title={editable ? "Move clip (arrow keys; Shift for fine steps)" : clip.label}
          {...bind(clip, "move")}>{clip.label}</button>
        {editable && <button type="button" className="tm-trim" aria-label={`Trim end of ${clip.label}`} title="Trim end (arrow keys; Shift for fine steps)" {...bind(clip, "end")} />}
      </div>;
    })}
  </div>;
}
