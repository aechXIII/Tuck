import assert from "node:assert/strict";
import test from "node:test";

import type { JsonObject } from "../../src/backend/types.ts";
import {
  applySavedEdits,
  createSavedEdits,
  readSavedEdits,
  savedEditsOf,
  type SavedTrack,
} from "../../src/features/editor/saved-edits.ts";
import { createEditorClip, type AudioTrack, type EditorClip } from "../../src/features/editor/types.ts";

function probedClip(path = "C:/videos/Replay.mp4"): EditorClip {
  const clip = createEditorClip(path);
  clip.probed = true;
  clip.probeData = { duration: 10, width: 1920, height: 1080 };
  clip.segments = [{ start: 0, end: 10 }];
  clip.audioTimeline = {
    enabled: true,
    sourceMuted: false,
    sourceGainDb: 0,
    sourceWaveformUrl: "http://127.0.0.1/source",
    sourceWaveformToken: "source-token",
    sourceWaveformLoading: false,
    sourceExtraTracks: [{ muted: false, gainDb: 0, waveformUrl: "http://127.0.0.1/mic", waveformToken: "mic", waveformLoading: false }],
    tracks: [],
  };
  return clip;
}

function music(path = "C:/music/song.mp3"): AudioTrack {
  return {
    id: "track-1",
    name: "song.mp3",
    path,
    sourceDuration: 120,
    gainDb: -6,
    mediaUrl: "http://127.0.0.1/old",
    mediaToken: "old",
    waveformUrl: "http://127.0.0.1/old-wave",
    waveformToken: "old-wave",
    clips: [{ id: "audio-1", timelineStart: 1, timelineDuration: 5, sourceIn: 0, sourceOut: 5, fadeIn: 0, fadeOut: 0, loop: false }],
  };
}

test("saved edits keep the edits and leave out links that only last while Tuck runs", () => {
  const clip = probedClip();
  clip.segments = [{ start: 1, end: 4 }, { start: 6, end: 9 }];
  clip.markers = [2.5];
  clip.rotation = 90;
  clip.audioTimeline!.sourceExtraTracks![0]!.muted = true;
  clip.audioTimeline!.tracks.push(music());
  const saved = savedEditsOf(clip);
  const text = JSON.stringify(saved);
  assert.ok(!text.includes("127.0.0.1") && !text.includes("token"));
  assert.deepEqual(saved.segments, clip.segments);
  assert.deepEqual(saved.markers, [2.5]);
  assert.equal(saved.audio?.extraTracks[0]?.muted, true);
  assert.equal(saved.audio?.tracks[0]?.path, "C:/music/song.mp3");
  assert.equal(readSavedEdits(saved as unknown as JsonObject)?.rotation, 90);
  assert.equal(readSavedEdits({ version: 2 }), null);
});

test("restoring keeps the video's own waveforms and takes the reopened tracks", () => {
  const clip = probedClip();
  const edited = probedClip();
  edited.segments = [{ start: 2, end: 5 }];
  edited.audioTimeline!.sourceGainDb = -3;
  edited.audioTimeline!.tracks.push(music());
  const saved = savedEditsOf(edited);
  const reopened = { ...music(), mediaUrl: "http://127.0.0.1/new", mediaToken: "new", waveformUrl: "", waveformToken: "" };
  applySavedEdits(clip, saved, [reopened]);
  assert.deepEqual(clip.segments, [{ start: 2, end: 5 }]);
  assert.equal(clip.audioTimeline?.sourceGainDb, -3);
  assert.equal(clip.audioTimeline?.sourceWaveformToken, "source-token");
  assert.equal(clip.audioTimeline?.sourceExtraTracks?.[0]?.waveformToken, "mic");
  assert.equal(clip.audioTimeline?.tracks[0]?.mediaToken, "new");
});

function harness(saved: JsonObject | null, missing: readonly string[] = []) {
  const clips: Record<string, EditorClip> = { "C:/videos/Replay.mp4": probedClip() };
  const saves: (JsonObject | null)[] = [];
  const steps: string[] = [];
  const notes: string[] = [];
  let enabled = true;
  const api = createSavedEdits({
    enabled: () => enabled,
    clip: (path) => clips[path],
    load: async () => saved,
    save: async (_path, edits) => {
      saves.push(edits);
    },
    openTracks: async (tracks: readonly SavedTrack[]) => ({
      kept: tracks.filter((track) => !missing.includes(track.name)).map((track) => ({ ...track, mediaUrl: "u", mediaToken: "t" })),
      missing: tracks.filter((track) => missing.includes(track.name)).map((track) => track.name),
    }),
    record: (_path, run, label) => {
      steps.push(label);
      run();
    },
    restored: () => {},
    notify: (message) => notes.push(message),
  });
  return { api, clips, saves, steps, notes, disable: () => (enabled = false) };
}

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

test("a video added again gets its edits back as one undo step, and says what it couldn't", async () => {
  const edited = probedClip();
  edited.segments = [{ start: 1, end: 3 }];
  edited.audioTimeline!.tracks.push(music());
  const { api, clips, steps, notes } = harness(savedEditsOf(edited) as unknown as JsonObject, ["song.mp3"]);
  await api.restore("C:/videos/Replay.mp4");
  assert.deepEqual(steps, ["restore edits"]);
  assert.deepEqual(clips["C:/videos/Replay.mp4"]!.segments, [{ start: 1, end: 3 }]);
  assert.equal(clips["C:/videos/Replay.mp4"]!.audioTimeline!.tracks.length, 0);
  assert.equal(notes.length, 1);
  assert.match(notes[0]!, /song\.mp3 isn't on the timeline anymore/);
  // the same video isn't restored twice in a run
  await api.restore("C:/videos/Replay.mp4");
  assert.deepEqual(steps, ["restore edits"]);
});

test("edits are kept a moment after they change, and a video back to how it opened keeps nothing", async () => {
  const { api, clips, saves } = harness(null);
  await api.restore("C:/videos/Replay.mp4");
  const clip = clips["C:/videos/Replay.mp4"]!;
  clip.markers = [4];
  api.edited("C:/videos/Replay.mp4");
  api.edited("C:/videos/Replay.mp4");
  await wait(600);
  assert.equal(saves.length, 1);
  assert.deepEqual((saves[0] as unknown as { markers: number[] }).markers, [4]);
  clip.markers = [];
  api.edited("C:/videos/Replay.mp4");
  await wait(600);
  assert.equal(saves.at(-1), null);
});

test("Clear saved edits puts the video back and keeps nothing, and removal writes what's waiting", async () => {
  const { api, clips, saves, steps } = harness(null);
  await api.restore("C:/videos/Replay.mp4");
  const clip = clips["C:/videos/Replay.mp4"]!;
  assert.equal(api.canClear("C:/videos/Replay.mp4"), false);
  clip.rotation = 180;
  assert.equal(api.canClear("C:/videos/Replay.mp4"), true);
  api.edited("C:/videos/Replay.mp4");
  api.forget("C:/videos/Replay.mp4");
  assert.equal((saves.at(-1) as unknown as { rotation: number }).rotation, 180);
  api.clear("C:/videos/Replay.mp4");
  assert.equal(clip.rotation, 0);
  assert.deepEqual(steps, ["clear saved edits"]);
  assert.equal(saves.at(-1), null);
});

test("with the setting off nothing comes back and nothing is kept", async () => {
  const edited = probedClip();
  edited.rotation = 90;
  const { api, clips, saves, steps, disable } = harness(savedEditsOf(edited) as unknown as JsonObject);
  disable();
  await api.restore("C:/videos/Replay.mp4");
  assert.equal(clips["C:/videos/Replay.mp4"]!.rotation, 0);
  assert.deepEqual(steps, []);
  clips["C:/videos/Replay.mp4"]!.rotation = 270;
  api.edited("C:/videos/Replay.mp4");
  await wait(600);
  assert.deepEqual(saves, []);
});
