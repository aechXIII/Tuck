import assert from "node:assert/strict";
import test from "node:test";

import { exportTimeAt, pieceTimeAt } from "../../src/features/preview/export-compare.ts";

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
