import assert from "node:assert/strict";
import test from "node:test";

import { aboutSize, lowSpaceOf, lowSpaceQuestion } from "../../src/features/export/space-check.ts";

const MB = 1024 * 1024;
const GB = 1024 * MB;

test("a refusal's sizes are read only when they are real numbers", () => {
  const space = { drive: "C:", needed_bytes: 2 * GB, free_bytes: GB, waiting_bytes: 0, exports: 1 };
  assert.deepEqual(lowSpaceOf({ space }), { drive: "C:", neededBytes: 2 * GB, likelyBytes: 2 * GB, freeBytes: GB, waitingBytes: 0, exports: 1 });
  assert.equal(lowSpaceOf({ space: { ...space, likely_bytes: 1.6 * GB } })?.likelyBytes, 1.6 * GB);
  // the likely size is never more than the room counted
  assert.equal(lowSpaceOf({ space: { ...space, likely_bytes: 3 * GB } })?.likelyBytes, 2 * GB);
  assert.equal(lowSpaceOf({}), null);
  assert.equal(lowSpaceOf({ space: { ...space, needed_bytes: "2 GB" } }), null);
  assert.equal(lowSpaceOf({ space: { ...space, free_bytes: -1 } }), null);
  assert.equal(lowSpaceOf(null), null);
  // a missing count or name still asks, with the plain wording
  assert.deepEqual(lowSpaceOf({ space: { needed_bytes: 5, free_bytes: 1 } }), { drive: "", neededBytes: 5, likelyBytes: 5, freeBytes: 1, waitingBytes: 0, exports: 1 });
});

test("sizes read in gigabytes with one decimal, or whole megabytes under one", () => {
  assert.equal(aboutSize(2.44 * GB), "2.4 GB");
  assert.equal(aboutSize(GB), "1.0 GB");
  assert.equal(aboutSize(600.4 * MB), "600 MB");
  assert.equal(aboutSize(0), "0 MB");
});

test("the question names the drive, the export and what's already waiting", () => {
  const one = { drive: "C:", neededBytes: 2.4 * GB, likelyBytes: 2.4 * GB, freeBytes: 1.2 * GB, waitingBytes: 0, exports: 1 };
  assert.deepEqual(lowSpaceQuestion(one), {
    title: "Not enough space on C:",
    body: "This export needs about 2.4 GB, and C: has 1.2 GB free.",
  });
  assert.equal(
    lowSpaceQuestion({ ...one, exports: 3, waitingBytes: 3 * GB, freeBytes: 5 * GB }).body,
    "These 3 exports need about 2.4 GB. C: has 5.0 GB free, and exports already waiting for it need about 3.0 GB.",
  );
  // Linux's root drive has no short name
  assert.deepEqual(lowSpaceQuestion({ ...one, drive: "" }), {
    title: "Not enough space on the drive",
    body: "This export needs about 2.4 GB, and the drive has 1.2 GB free.",
  });
  assert.equal(
    lowSpaceQuestion({ ...one, drive: "", waitingBytes: GB }).body,
    "This export needs about 2.4 GB. The drive has 1.2 GB free, and exports already waiting for it need about 1.0 GB.",
  );
});

test("a Quality estimate gives its size and the most it might be", () => {
  const quality = { drive: "C:", neededBytes: 1.25 * GB, likelyBytes: GB, freeBytes: 1.1 * GB, waitingBytes: 0, exports: 1 };
  assert.equal(lowSpaceQuestion(quality).body, "This export needs about 1.0 GB, maybe up to 1.3 GB, and C: has 1.1 GB free.");
  assert.equal(
    lowSpaceQuestion({ ...quality, waitingBytes: 2 * GB, freeBytes: 3 * GB }).body,
    "This export needs about 1.0 GB, maybe up to 1.3 GB. C: has 3.0 GB free, and exports already waiting for it need about 2.0 GB.",
  );
  // sizes that round to the same number are given once
  assert.equal(
    lowSpaceQuestion({ ...quality, likelyBytes: 1.21 * GB, neededBytes: 1.24 * GB }).body,
    "This export needs about 1.2 GB, and C: has 1.1 GB free.",
  );
});
