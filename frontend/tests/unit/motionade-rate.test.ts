import test from "node:test";
import assert from "node:assert/strict";
import { madeFps, parseInterpolatedRate } from "../../src/features/export/motionade.ts";

test("Interpolated fps reads a rate or a multiple of the recording", () => {
  assert.deepEqual(parseInterpolatedRate("1200"), { fps: 1200 });
  assert.deepEqual(parseInterpolatedRate(" 1200 fps "), { fps: 1200 });
  assert.deepEqual(parseInterpolatedRate("20x"), { multiple: 20 });
  assert.deepEqual(parseInterpolatedRate("2,5 X"), { multiple: 2.5 });
  for (const unread of ["", "x", "6xx", "-5x", "abc", "20 x 2"]) assert.equal(parseInterpolatedRate(unread), null, unread);
});

test("a multiple's rate follows the recording, and a rate stays as typed", () => {
  const base = { enabled: true, fps: 1200, speed: "medium", tuning: "weak", gpu: true, half_size: false };
  assert.equal(madeFps(base, 240), 1200);
  assert.equal(madeFps({ ...base, multiple: 20 }, 240), 4800);
  // a recording not read yet has no rate to multiply
  assert.equal(madeFps({ ...base, multiple: 20 }, 0), 0);
});
