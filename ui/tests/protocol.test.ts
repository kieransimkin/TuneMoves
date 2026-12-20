import test from "node:test";
import assert from "node:assert/strict";
import { demo, validateSnapshot, editableNote } from "../src/snapshot.ts";
import { clipEditCommand, commandPayload, secondsToTick, timelineEditCommand, nativeStatus, renderedAudio } from "../src/commands.ts";

function snapshot() { return structuredClone(demo); }
test("validates the original demo and rejects prototype/script data instead of using it", () => {
  assert.equal(validateSnapshot(snapshot()).lanes[0].content.items[0].value, 60);
  const value = { ...snapshot(), arbitrary_script: "alert(1)" };
  assert.equal("arbitrary_script" in validateSnapshot(value), false);
  assert.throws(() => validateSnapshot({ ...snapshot(), revision: NaN }));
});
test("legacy snapshots are read-only and cannot request commands without a score clock", () => {
  const value = snapshot() as unknown as Record<string, unknown>;
  delete value.editing; delete value.ticks_per_beat; delete value.tempo_changes;
  assert.equal(validateSnapshot(value).editing.enabled, false);
  value.editing = { enabled: true, can_undo: false, can_redo: false };
  assert.throws(() => validateSnapshot(value), /score clock/);
});
test("requires paired note identities and matching pitch metadata", () => {
  const value = snapshot(); value.lanes[0].content.items[0].id = "stale:1";
  assert.throws(() => validateSnapshot(value), /note ID/);
  const duplicate = snapshot(); duplicate.lanes[0].content.items[1].id = duplicate.lanes[0].content.items[0].id;
  assert.throws(() => validateSnapshot(duplicate), /duplicate/);
  const pitch = snapshot(); pitch.lanes[0].content.items[0].pitch = 61;
  assert.throws(() => validateSnapshot(pitch), /pitch metadata/);
});
test("retains imported zero-duration notes for display and field editing", () => {
  const value = snapshot(); const note = value.lanes[0].content.items[0]; note.end_tick = note.start_tick; note.end = note.start;
  assert.equal(validateSnapshot(value).lanes[0].content.items[0].end_tick, 0);
});
test("rejects unordered tempos and invalid channel, mixer, or pitch values", () => {
  const tempo = snapshot(); tempo.tempo_changes.push({ tick: 0, microseconds_per_beat: 600000 });
  assert.throws(() => validateSnapshot(tempo), /ordered/);
  const channel = snapshot(); channel.lanes[0].content.items[0].channel = 16; assert.throws(() => validateSnapshot(channel));
  const mixer = snapshot(); mixer.lanes[0].mixer.gain_db = Infinity; assert.throws(() => validateSnapshot(mixer));
  const pitch = snapshot(); pitch.lanes[0].content.items[0].value = 128; assert.throws(() => validateSnapshot(pitch));
});
test("converts wall-clock seconds across a tempo boundary", () => {
  const clock = { ticks_per_beat: 480, tempo_changes: [{ tick: 0, microseconds_per_beat: 500000 }, { tick: 960, microseconds_per_beat: 1000000 }] };
  assert.equal(secondsToTick(0.5, clock), 480);
  assert.equal(secondsToTick(1, clock), 960);
  assert.equal(secondsToTick(2, clock), 1440);
  assert.throws(() => secondsToTick(-1, clock));
});
test("a move preserves tick duration across tempo changes, while resize changes only its edge", () => {
  const project = snapshot(); project.tempo_changes.push({ tick: 960, microseconds_per_beat: 1000000 });
  const note = project.lanes[0].content.items[0]; assert.ok(editableNote(note));
  const moved = timelineEditCommand(project, "track", note, { start: 2, end: 2.8, value: 62 }, "move");
  assert.equal(moved.type, "update_note");
  if (moved.type === "update_note") assert.deepEqual(moved.changes, { start_tick: 1440, end_tick: 2208, pitch: 62 });
  const resized = timelineEditCommand(project, "track", note, { start: 0, end: 2, value: 60 }, "end");
  if (resized.type === "update_note") assert.deepEqual(resized.changes, { start_tick: 0, end_tick: 1440, pitch: 60 });
});
test("a native render must match the current project revision and use a local URL", () => {
  const project = { ...demo, session_id: "a".repeat(32) };
  const data = { project_id: demo.project_id, session_id: project.session_id, revision: 0, url: "file:///tmp/tunemoves/render.wav", name: "render.wav", duration_seconds: 8 };
  assert.equal(renderedAudio(data, project).revision, 0);
  assert.throws(() => renderedAudio({ ...data, revision: 1 }, project), /older project revision/);
  assert.throws(() => renderedAudio({ ...data, session_id: "b".repeat(32) }, project), /session/);
  assert.throws(() => renderedAudio({ ...data, project_id: "other" }, project));
  assert.throws(() => renderedAudio({ ...data, url: "https://example.com/audio.wav" }, project));
  assert.throws(() => renderedAudio({ ...data, url: "file://remote/share.wav" }, project));
});
test("command statuses are typed, bounded display strings", () => {
  assert.deepEqual(nativeStatus({ request_id: "r", ok: true, message: "Saved" }), { request_id: "r", ok: true, message: "Saved" });
  assert.throws(() => nativeStatus({ request_id: "r", ok: "true", message: "Saved" }));
});
test("oversize UTF-8 commands are rejected before the UI enters an in-flight state", () => {
  const envelope = { request_id: "r", project_id: "p", session_id: "s", expected_revision: 0, command: { type: "add_track" as const, name: "Track" } };
  assert.deepEqual(JSON.parse(commandPayload(envelope)), envelope);
  assert.throws(() => commandPayload({ ...envelope, session_id: "" }), /native project session/);
  assert.throws(() => commandPayload({ ...envelope, command: { type: "add_track", name: "🎵".repeat(40000) } }), /size limit/);
});
test("native session identity is retained while legacy snapshots omit it", () => {
  const value = { ...snapshot(), session_id: "a".repeat(32) };
  assert.equal(validateSnapshot(value).session_id, "a".repeat(32));
  assert.equal(validateSnapshot(snapshot()).session_id, undefined);
  assert.throws(() => validateSnapshot({ ...value, session_id: "invalid" }), /session ID/);
});

test("verified audio clips project as bounded blocks without local source paths", () => {
  const base = structuredClone(demo);
  const lane = { ...base.lanes[0], content: { type: "notes", items: [] },
    audio_clips: [{ id: "clip-1", start: 2, end: 3.5, label: "Take", path: "C:/private/take.wav" }] };
  const result = validateSnapshot({ ...base, lanes: [lane] });
  assert.deepEqual(result.lanes[0].audio_clips, [{ id: "clip-1", start: 2, end: 3.5, label: "Take" }]);
  assert.throws(() => validateSnapshot({ ...base, lanes: [
    { ...lane, audio_clips: [{ ...lane.audio_clips[0], end: 1 }] },
  ] }), /Invalid audio clip block/);
});

test("clip edits retain exact source bounds without letting a browser load a path", () => {
  const base = snapshot();
  const lane = { ...base.lanes[0], content: { type: "notes", items: [] }, audio_track: true,
    audio_clips: [{ id: "take", label: "Take", start: 1, end: 1.1, start_tick: 960, source_start: 0,
      source_end: 4800, source_frames: 5000, sample_rate: 48000, fade_in: 0, fade_out: 0,
      gain_db: 0, path: "C:/private/take.wav" }] };
  base.tempo_changes.push({ tick: 960, microseconds_per_beat: 1000000 });
  const state = validateSnapshot({ ...base, lanes: [lane] });
  const clip = state.lanes[0].audio_clips![0];
  assert.ok(clip.edit); assert.equal(clip.edit.source_frames, 5000);
  assert.ok(!JSON.stringify(state).includes("private"));
  const fields = { beat: "3.5", first: "100", last: "4000", fadeIn: "50",
    fadeOut: "80", gain: "-3", label: "Take A" };
  const command = clipEditCommand(state, lane.id, clip, fields);
  assert.deepEqual(command, { type: "update_audio_clip", track_id: lane.id, clip_id: "take",
    changes: { start_tick: 1680, source_start: 100, source_end: 4000, fade_in: 50, fade_out: 80,
      gain_db: -3, label: "Take A" } });
  assert.throws(() => clipEditCommand(state, lane.id, clip, { ...fields, last: "5001" }), /source WAV/);
  assert.throws(() => clipEditCommand(state, lane.id, clip, { ...fields, fadeIn: "3890" }), /overlapping/);
  assert.throws(() => clipEditCommand(state, lane.id, clip, { ...fields, beat: "5000000" }), /seven days/);
  assert.equal(clipEditCommand(state, lane.id, clip, { beat:"2", first:"0", last:"4800",
    fadeIn:"0", fadeOut:"0", gain:"0", label:"Take" }), null);
  assert.equal(validateSnapshot({ ...base, lanes: [{ ...lane, audio_clips: [] }] }).lanes[0].audio_track, true);
});


import { clipGesture, gestureCommand } from "../src/clipGestures.ts";
test("clip gestures move ticks, not source duration, across a tempo change", () => {
  const state = { ticks_per_beat: 480, tempo_changes: [{tick:0,microseconds_per_beat:500000},{tick:960,microseconds_per_beat:1000000}] };
  const clip = { id:"id", label:"Take", start:0.5, end:1.5, edit:{start_tick:480, sample_rate:8000,
    source_frames:24000, source_start:8000, source_end:16000, fade_in:3000, fade_out:3000, gain_db:0} };
  const moved = clipGesture(state,clip,"move",1)!;
  assert.deepEqual(moved,{start:1.5,end:2.5,changes:{start_tick:1200}});
  assert.deepEqual(gestureCommand("track","id",moved), {type:"update_audio_clip",track_id:"track",clip_id:"id",changes:{start_tick:1200}});
  assert.equal(clipGesture(state,clip,"move",-100)?.start,0);
  assert.equal(clipGesture(state,clip,"move",0),null);
  const left = clipGesture(state,clip,"start",0.75)!;
  assert.equal(left.start,1.25); assert.equal(left.end,1.5);
  assert.deepEqual(left.changes,{start_tick:1080,source_start:14000,fade_in:1000,fade_out:1000});
  const right = clipGesture(state,clip,"end",100)!;
  assert.equal(right.start,0.5); assert.equal(right.end,2.5);
  assert.deepEqual(right.changes,{source_end:24000});
  assert.equal(clipGesture(state,clip,"start",-100)?.start,0);
  assert.equal(clipGesture(state,clip,"end",-100)?.changes.source_end,8001);
  assert.equal(clipGesture(state,{...clip,edit:undefined},"move",1),null);
});

test("sample-locked clip moves and trims use its original sample clock", () => {
  const clock = { ticks_per_beat: 480, tempo_changes: [{tick:0,microseconds_per_beat:1000000}] };
  const locked = { id:"clip", label:"Audio", start:0.500125, end:1.500125, edit:{
    start_tick:240, sample_anchor:{sample:4001,sample_rate:8000}, sample_rate:8000,
    source_frames:12000, source_start:0, source_end:8000, fade_in:0, fade_out:0, gain_db:0,
  } };
  const move = clipGesture(clock, locked, "move", 0.000125);
  assert.deepEqual(move?.changes, {sample_anchor:{sample:4002,sample_rate:8000}});
  const trim = clipGesture(clock, locked, "start", 0.125);
  assert.deepEqual(trim?.changes, {sample_anchor:{sample:5001,sample_rate:8000}, source_start:1000});
  assert.ok(Math.abs(trim!.end - locked.end) < 1e-10);
});

test("clip inspector toggles between absolute samples and the current score tick", () => {
  const project = {...demo, sample_rate: 48000};
  const clip = {id:"clip", label:"Take", start:0.5, end:0.6, edit:{
    start_tick:480, sample_rate:48000, source_frames:4800, source_start:0, source_end:4800,
    fade_in:0, fade_out:0, gain_db:0,
  }};
  const fields = {beat:"1", sample:"24001", first:"0", last:"4800", fadeIn:"0", fadeOut:"0", gain:"0", label:"Take"};
  const lock = clipEditCommand(project, "track", clip, {...fields, timebase:"samples"});
  assert.equal(lock?.type, "update_audio_clip");
  if (lock?.type === "update_audio_clip") {
    assert.deepEqual(lock.changes.sample_anchor,{sample:24001,sample_rate:48000});
    assert.equal(lock.changes.start_tick, undefined);
  }
  const anchored = {...clip,start:24001/48000, edit:{...clip.edit,sample_anchor:{sample:24001,sample_rate:48000}}};
  assert.equal(clipEditCommand(project,"track",anchored,{...fields,timebase:"samples"}), null);
  const unlocked = clipEditCommand(project,"track",anchored,{...fields,timebase:"beats"});
  if (unlocked?.type === "update_audio_clip") {
    assert.equal(unlocked.changes.sample_anchor,null);
    assert.equal(unlocked.changes.start_tick,480);
  }
});
