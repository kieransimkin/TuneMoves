import { useEffect, useState } from "react";
import type { MixAutomationCurve } from "./automation";

export function MixAutomationControls({ curves, omitted, curve, select, sampleRate, duration, editPoint, editEnabled }: {
  curves: MixAutomationCurve[];
  omitted: number;
  curve?: MixAutomationCurve;
  select: (id: string) => void;
  sampleRate: number;
  duration: number;
  editPoint?: (curveId: string, tick: number) => void;
  editEnabled?: boolean;
}) {
  const [index, setIndex] = useState(0);
  useEffect(() => setIndex(0), [curve?.id]);
  const count = curve?.points.length ?? 0;
  const position = Math.min(index, Math.max(0, count - 1));
  const point = curve?.points[position];
  if (!curves.length && !omitted) return null;
  const jump = (where: number) => setIndex(Math.max(0, Math.min(count - 1, where)));
  const reported = point && curve?.parameter === "gain"
    ? `${point.value > 0 ? "+" : ""}${point.value} dB offset`
    : point && point.value === 0 ? "centred" : point && `${Math.round(Math.abs(point.value) * 100)}% ${point.value < 0 ? "left" : "right"}`;
  return <section className="tm-mix-automation" aria-label="Mix automation preview">
    <div className="toolbar">
      <label>Mix automation <select value={curve?.id ?? ""} onChange={event => select(event.target.value)}>
        <option value="">Hide automation</option>
        {curves.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
      </select></label>
      {omitted > 0 && <small>{omitted} curves omitted by the timeline limits.</small>}
    </div>
    {point && curve && <div className="tm-automation-readout">
      <div className="toolbar" role="group" aria-label="Inspect authored automation points" tabIndex={0}
        onKeyDown={event => {
          const keys: Record<string, number> = { ArrowLeft: position - 1, ArrowRight: position + 1, Home: 0, End: count - 1 };
          if (!Object.hasOwn(keys, event.key) || event.ctrlKey || event.metaKey || event.altKey) return;
          event.preventDefault(); event.stopPropagation(); jump(keys[event.key]);
        }}>
        <button type="button" onClick={() => jump(position - 1)} disabled={position === 0}>Previous point</button>
        <button type="button" onClick={() => jump(position + 1)} disabled={position === count - 1}>Next point</button>
        {editPoint && <button type="button" disabled={!editEnabled}
          onClick={() => editPoint(curve.id, point.tick)}>Edit selected point…</button>}
        <output aria-live="polite">Point {position + 1} of {count} · tick {point.tick} · {(point.sample / sampleRate).toFixed(3)} s · {reported}</output>
      </div>
      <p className="panel-help">Read-only, on the project sample clock. {curve.parameter === "gain"
        ? "The curve shows relative linear amplitude; point values are authored dB offsets."
        : "The curve shows stereo balance (left to right)."} {curve.disabled && "This route is muted or disabled. "}
        {point.sample / sampleRate > duration && "This point lies beyond the loaded audio. "}
        {editPoint ? "Open the native editor to edit this point." : "Open the project in TuneMoves to edit points."}</p>
    </div>}
  </section>;
}
