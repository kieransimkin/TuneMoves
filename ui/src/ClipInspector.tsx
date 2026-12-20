import { useState, type FormEvent } from "react";
import { clipEditCommand, type ProjectCommand } from "./commands";
import type { AudioClipBlock, ProjectLane, ProjectSnapshot } from "./snapshot";

export function ClipInspector({ project, lane, clip, enabled, select, send, error }: {
  project: ProjectSnapshot; lane: ProjectLane; clip?: AudioClipBlock; enabled: boolean;
  select: (id: string) => void; send: (command: ProjectCommand) => void; error: (message: string) => void;
}) {
  const edit = clip?.edit;
  const destinations = project.lanes.filter(other => other.audio_track && other.id !== lane.id);
  const [destination, setDestination] = useState("");
  const [beat, setBeat] = useState(String(edit ? edit.start_tick / project.ticks_per_beat : 0));
  const [timebase, setTimebase] = useState<"beats" | "samples">(edit?.sample_anchor ? "samples" : "beats");
  const anchorRate = edit?.sample_anchor?.sample_rate ?? project.sample_rate ?? 48000;
  const [sample, setSample] = useState(String(edit?.sample_anchor?.sample ?? edit?.project_sample ?? Math.round((clip?.start ?? 0) * anchorRate)));
  const [first, setFirst] = useState(String(edit?.source_start ?? 0));
  const [last, setLast] = useState(String(edit?.source_end ?? 0));
  const [fadeIn, setFadeIn] = useState(String(edit?.fade_in ?? 0));
  const [fadeOut, setFadeOut] = useState(String(edit?.fade_out ?? 0));
  const [gain, setGain] = useState(String(edit?.gain_db ?? 0));
  const [label, setLabel] = useState(clip?.label ?? "");

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!enabled || !clip || !edit) return;
    try {
      const command = clipEditCommand(project, lane.id, clip, {
        beat, sample, timebase, first, last, fadeIn, fadeOut, gain, label,
      });
      if (command) send(command);
    } catch (reason) {
      error(reason instanceof Error ? reason.message : "Invalid clip edit.");
    }
  }

  return <section className="inspector" aria-labelledby="clip-heading">
    <div className="panel-heading"><div><p className="eyebrow">AUDIO CLIP</p>
      <h2 id="clip-heading">{clip?.label ?? "No clips on this track"}</h2></div>
      {edit && <span>{edit.sample_rate.toLocaleString()} Hz source</span>}
    </div>
    {clip && <label>Clip <select value={clip.id} onChange={e => select(e.target.value)}>
      {lane.audio_clips?.map((item, index) => <option key={item.id} value={item.id}>
        {index + 1}. {item.label} ({item.start.toFixed(2)} s)
      </option>)}
    </select></label>}
    {clip && edit && <form className="clip-form" onSubmit={submit}>
      <fieldset disabled={!enabled} className="note-fields">
        <label>Clip label <input value={label} onChange={e => setLabel(e.target.value)} maxLength={512} required /></label>
        <label>Clip timebase <select value={timebase} onChange={e => setTimebase(e.target.value === "samples" ? "samples" : "beats")}>
          <option value="beats">Beats (follow tempo)</option>
          <option value="samples">Absolute samples (fixed time)</option>
        </select></label>
        {timebase === "samples"
          ? <label>Start sample ({anchorRate.toLocaleString()} Hz) <input type="number" min="0" step="1" value={sample}
              onChange={e => setSample(e.target.value)} required /></label>
          : <label>Start in beats <input type="number" min="0" step="any" value={beat} onChange={e => setBeat(e.target.value)} required /></label>}
        <label>Clip gain (dB) <input type="number" min="-96" max="12" step="any" value={gain} onChange={e => setGain(e.target.value)} required /></label>
        <label>Source in (samples) <input type="number" min="0" max={edit.source_frames - 1} step="1" value={first} onChange={e => setFirst(e.target.value)} required /></label>
        <label>Source out (exclusive) <input type="number" min="1" max={edit.source_frames} step="1" value={last} onChange={e => setLast(e.target.value)} required /></label>
        <label>Fade in (samples) <input type="number" min="0" max={edit.source_frames} step="1" value={fadeIn} onChange={e => setFadeIn(e.target.value)} required /></label>
        <label>Fade out (samples) <input type="number" min="0" max={edit.source_frames} step="1" value={fadeOut} onChange={e => setFadeOut(e.target.value)} required /></label>
        <div className="field-actions"><button className="primary" type="submit">Apply clip</button>
          <button className="subtle-danger" type="button" onClick={() => send({
            type: "remove_audio_clip", track_id: lane.id, clip_id: clip.id,
          })}>Remove clip</button></div>
      </fieldset>
    </form>}
    {clip && edit && destinations.length > 0 && <form className="inline-form clip-form" onSubmit={event => {
      event.preventDefault();
      if (enabled && destinations.some(other => other.id === destination)) send({
        type: "move_audio_clip", track_id: lane.id, clip_id: clip.id, target_track_id: destination,
      });
    }}>
      <label>Destination audio track <select value={destination} onChange={event => setDestination(event.target.value)} disabled={!enabled}>
        <option value="">Choose a track</option>
        {destinations.map(other => <option key={other.id} value={other.id}>{other.title}</option>)}
      </select></label><button type="submit" disabled={!enabled || !destination}>Move clip to track</button>
    </form>}
    <p className="panel-help">{edit
      ? "Beat starts follow tempo; absolute samples stay fixed in time. Neither mode stretches or rewrites the source WAV."
      : clip ? "Open the original project in the desktop app to edit this take." : "Removing a clip leaves its original WAV untouched."}</p>
  </section>;
}
