import assert from "node:assert/strict";
import test from "node:test";
import { createCopyFeedback, type CopyFeedbackClock, type CopyFeedbackState } from "../../src/ui/copy-feedback.ts";

function setup() {
  let time = 0;
  let next = 0;
  const timers = new Map<number, { at: number; run: () => void }>();
  const states: CopyFeedbackState[] = [];
  const clock: CopyFeedbackClock = {
    now: () => time,
    later: (run, delay) => {
      const id = ++next;
      timers.set(id, { at: time + delay, run });
      return id;
    },
    cancel: (id) => {
      timers.delete(id);
    },
  };
  const feedback = createCopyFeedback((state) => states.push(state), clock);
  const advance = (milliseconds: number) => {
    const end = time + milliseconds;
    for (;;) {
      const task = [...timers].filter(([, timer]) => timer.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
      if (!task) break;
      time = task[1].at;
      timers.delete(task[0]);
      task[1].run();
    }
    time = end;
  };
  return { feedback, advance, state: () => states.at(-1), timers };
}

test("a quick click shows the press for 80 ms and the check at once", () => {
  const { feedback, advance, state } = setup();
  feedback.press();
  advance(10);
  feedback.release();
  feedback.succeed();
  assert.deepEqual(state(), { pressed: true, copied: true });
  advance(69);
  assert.equal(state()?.pressed, true);
  advance(1);
  assert.deepEqual(state(), { pressed: false, copied: true });
  advance(1429);
  assert.equal(state()?.copied, true);
  advance(1);
  assert.equal(state()?.copied, false);
});

test("a long press lets go at once and a canceled press never shows a copy", () => {
  const { feedback, advance, state } = setup();
  feedback.press();
  advance(200);
  feedback.release();
  assert.deepEqual(state(), { pressed: false, copied: false });
  feedback.press();
  advance(5);
  feedback.release(true);
  assert.deepEqual(state(), { pressed: false, copied: false });
  advance(200);
  assert.equal(state()?.copied, false);
});

test("a new copy clears the old check without cutting its press short", () => {
  const { feedback, advance, state } = setup();
  feedback.succeed();
  advance(1200);
  feedback.press();
  feedback.clearCopied();
  assert.deepEqual(state(), { pressed: true, copied: false });
  feedback.release();
  feedback.succeed();
  advance(300);
  assert.equal(state()?.copied, true);
  advance(1200);
  assert.equal(state()?.copied, false);
});

test("after dispose no timers are left and a late success shows nothing", () => {
  const { feedback, advance, state, timers } = setup();
  feedback.press();
  feedback.release();
  feedback.succeed();
  feedback.dispose();
  assert.equal(timers.size, 0);
  feedback.succeed();
  advance(2000);
  assert.deepEqual(state(), { pressed: false, copied: false });
});
