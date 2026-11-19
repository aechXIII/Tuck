import assert from "node:assert/strict";
import test from "node:test";

import { isComparePreviewProgress } from "../../src/backend/compare-types.ts";
import { compareKey, exportTimeAt, pieceSpans, pieceTimeAt, reachedPieceEnd } from "../../src/features/preview/export-compare.ts";

test("a piece's progress has its counts, and a picture only once there is one", () => {
  const chunk = { index: 0, start: 4, seconds: 3, url: "http://x/0" };
  const progress = { piece: 2, start: 4, seconds: 15, chunk_seconds: 3, made: 15, total: 900, still_url: null, chunks: [chunk], rendering: true };
  assert.equal(isComparePreviewProgress(progress), true);
  assert.equal(isComparePreviewProgress({ ...progress, still_url: "http://x/y" }), true);
  assert.equal(isComparePreviewProgress({ ...progress, made: -1 }), false);
  assert.equal(isComparePreviewProgress({ ...progress, start: undefined }), false);
  assert.equal(isComparePreviewProgress({ ...progress, still_url: undefined }), false);
  assert.equal(isComparePreviewProgress({ ...progress, chunks: [{ ...chunk, url: 1 }] }), false);
  assert.equal(isComparePreviewProgress({ ...progress, rendering: "yes" }), false);
});

test("Motionade's piece depends on its picture, not on how the export is encoded", () => {
  const motionade = { source: "a.mp4", motionade: { blend: { amount: 1 } }, target_size_bytes: 10, video_encoder: "libx264" };
  const key = compareKey(motionade);
  assert.equal(compareKey({ ...motionade, target_size_bytes: 20, video_encoder: "h264_nvenc", _request_id: 4 }), key);
  assert.notEqual(compareKey({ ...motionade, motionade: { blend: { amount: 2 } } }), key);
  // every other task's piece is encoded like its export
  const compress = { source: "a.mp4", target_size_bytes: 10 };
  assert.equal(compareKey({ ...compress, _request_id: 9 }), compareKey(compress));
  assert.notEqual(compareKey({ ...compress, target_size_bytes: 20 }), compareKey(compress));
});

test("the piece's place on the timeline follows the kept footage across a cut", () => {
  const segments = [{ start: 0, end: 10 }, { start: 12, end: 20 }];
  assert.deepEqual(pieceSpans(segments, { start: 8, seconds: 3 }), [{ start: 8, end: 10 }, { start: 12, end: 13 }]);
  assert.deepEqual(pieceSpans(null, { start: 4, seconds: 3 }), [{ start: 4, end: 7 }]);
  // a placed timeline's time is already the export's
  assert.deepEqual(pieceSpans([{ start: 5, end: 10, timeline_start: 0 }], { start: 1, seconds: 3 }), [{ start: 1, end: 4 }]);
});

test("playback repeats at the piece's end, but a jump past it is the user seeking away", () => {
  const range = { start: 4, seconds: 3 };
  assert.equal(reachedPieceEnd(range, 6.5), false);
  assert.equal(reachedPieceEnd(range, 6.98), true);
  assert.equal(reachedPieceEnd(range, 7.1), true);
  assert.equal(reachedPieceEnd(range, 9), false);
  assert.equal(reachedPieceEnd(range, null), false);
});

test("segments never moved play back to back, so the playhead's source time maps across the cuts", () => {
  const segments = [{ start: 0, end: 10 }, { start: 12, end: 20 }];
  assert.equal(exportTimeAt(segments, 4), 4);
  assert.equal(exportTimeAt(segments, 13), 11);
  // a cut between segments isn't in the export
  assert.equal(exportTimeAt(segments, 11), null);
  assert.equal(exportTimeAt(segments, 20), null);
});

test("a placed timeline's time and an untouched video's are already the export's", () => {
  assert.equal(exportTimeAt([{ start: 5, end: 10, timeline_start: 0 }, { start: 12, end: 20, timeline_start: 7 }], 6), 6);
  assert.equal(exportTimeAt(null, 42), 42);
});

test("the piece follows the export from its own start, and only for its length", () => {
  const piece = { start: 7, seconds: 3 };
  assert.equal(pieceTimeAt(piece, 8.5), 1.5);
  assert.equal(pieceTimeAt(piece, 6.9), null);
  assert.equal(pieceTimeAt(piece, 10), null);
  assert.equal(pieceTimeAt(piece, null), null);
});
