export interface MixAutomationTarget { id: string; title: string; has_points: boolean }

export interface AutomationPoint { tick: number; sample: number; value: number }
export interface MixAutomationCurve {
  id: string;
  title: string;
  parameter: "gain" | "balance";
  initial: number;
  disabled: boolean;
  points: AutomationPoint[];
}

/** Share the render's zero-point/last-tick-wins behavior on the project sample clock. */
export function curvePoints(curve: MixAutomationCurve, sampleRate: number, duration: number) {
  const toPlot = (value: number) => curve.parameter === "gain" ? 10 ** (value / 20) : value;
  const knots = new Map<number, number>([[0, toPlot(curve.initial)]]);
  for (const point of curve.points) knots.set(point.sample / sampleRate, toPlot(point.value));
  const points: { time: number; value: number }[] = [];
  for (const [time, value] of knots) {
    if (time > duration) {
      const previous = points.at(-1)!;
      if (previous.time < duration) {
        const t = (duration - previous.time) / (time - previous.time);
        points.push({ time: duration, value: previous.value + (value - previous.value) * t });
      }
      break;
    }
    points.push({ time, value });
  }
  const last = points.at(-1)!;
  if (last.time < duration) points.push({ time: duration, value: last.value });
  return points;
}
