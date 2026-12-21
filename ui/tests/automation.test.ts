import { strict as assert } from "node:assert";
import { test } from "node:test";
import { curvePoints, type MixAutomationCurve } from "../src/automation.ts";
import { demo, validateSnapshot } from "../src/snapshot.ts";

const gain: MixAutomationCurve = {
  id: "master:gain", title: "Master · Gain offset", parameter: "gain", initial: 0, disabled: false,
  points: [{tick: 480, sample: 24000, value: -20}, {tick: 960, sample: 72000, value: 0}],
};
const snapshot = (curves: MixAutomationCurve[]) => ({
  ...demo, sample_rate: 48000, automation: { curves, omitted: 0 },
});

test("gain graph is linear in amplitude, clips at media extent, and holds its last value", () => {
  const during = curvePoints(gain, 48000, 1);
  assert.deepEqual(during, [{time: 0, value: 1}, {time: 0.5, value: 0.1}, {time: 1, value: 0.55}]);
  assert.deepEqual(curvePoints(gain, 48000, 2).at(-1), {time: 2, value: 1});
});

test("last authored tick wins on a shared sample; balance follows actual values", () => {
  const balance: MixAutomationCurve = { ...gain, parameter: "balance", initial: -0.3,
    points: [{tick: 0, sample: 0, value: 0.1}, {tick: 1, sample: 0, value: 0.9}, {tick: 2, sample: 48000, value: -1}] };
  assert.deepEqual(curvePoints(balance, 48000, 2), [
    {time: 0, value: 0.9}, {time: 1, value: -1}, {time: 2, value: -1},
  ]);
  assert.equal(validateSnapshot(snapshot([balance])).automation.curves[0].points.length, 3);
});

test("projection is additive, rejects malformed points without enabling editing", () => {
  const {automation: _automation, ...legacy} = demo;
  const old = validateSnapshot(legacy);
  assert.deepEqual(old.automation, {curves: [], omitted: 0});
  assert.equal(old.editing.enabled, false);
  for (const bad of [
    [gain, gain],
    [{...gain, initial: 1}],
    [{...gain, points: [{...gain.points[0], value: -100}]}],
    [{...gain, points: [gain.points[1], gain.points[0]]}],
    [{...gain, points: [gain.points[0], {...gain.points[1], sample: 1}]}],
    [{...gain, points: [{...gain.points[0], sample: 232243200000}]}],
  ]) assert.throws(() => validateSnapshot(snapshot(bad)), /automation/i);
  assert.throws(() => validateSnapshot({...snapshot([gain]), sample_rate: undefined}), /automation/i);
  assert.deepEqual(validateSnapshot(snapshot([gain])).automation.curves, [gain]);
});

test("draft targets are additive and kept only in an editable native-session snapshot", () => {
  const target = {id: "master:gain", title: "Master", has_points: false};
  const native = {...demo, session_id: "a".repeat(32), editing: {...demo.editing, enabled: true},
    automation_targets: [target]};
  assert.deepEqual(validateSnapshot(native).automation_targets, [target]);
  assert.deepEqual(validateSnapshot({...native, session_id: undefined}).automation_targets, []);
  assert.deepEqual(validateSnapshot({...native, editing: demo.editing}).automation_targets, []);
  assert.throws(() => validateSnapshot({...native, automation_targets: [target, target]}), /automation target/i);
});
