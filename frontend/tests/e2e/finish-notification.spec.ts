import { expect, test, type Page } from "@playwright/test";

import { healthyBackendFixture, installFakeBackend, type FakeBackendFixture } from "../fixtures/fake-backend";

const VIDEO = "C:\\videos\\Alpha.mp4";
const RESULT = "C:\\videos\\Alpha_tucked.mp4";

const running = { id: "a", source: "Alpha.mp4", source_path: VIDEO, state: "running", progress: 50 };
const done = { id: "a", source: "Alpha.mp4", source_path: VIDEO, state: "completed", result_path: RESULT, result_size: 9_000_000 };

function fixtureFor(states: unknown[], after: unknown): FakeBackendFixture {
  const fixture = healthyBackendFixture();
  fixture.startup.files = [VIDEO];
  fixture.responses.probeFile = { ok: true, data: { duration: 12, width: 1920, height: 1080, fps: 30, has_audio: true, file_size: 15_000_000 } };
  fixture.responseSequences = { getQueueState: states };
  fixture.responses.getQueueState = after;
  return fixture;
}

async function open(page: Page, fixture: FakeBackendFixture): Promise<void> {
  await page.setViewportSize({ width: 1240, height: 800 });
  await installFakeBackend(page, fixture);
  await page.goto("/");
}

const callsTo = (page: Page, method: string) =>
  page.evaluate((name) => (window.__tuckFakeBackendCalls ?? []).filter((call) => call.method === name).map((call) => call.args), method);

// the shell sends this when a button on the system notification is pressed
const press = (page: Page, action: string, exportId: string) =>
  page.evaluate(([name, id]) => window.__tuckNotificationAction?.({ action: name, exportId: id }), [action, exportId] as const);

test("one finished export's notification names the file and its size, and its buttons copy and show it", async ({ page }) => {
  await open(page, fixtureFor([{ items: [running] }], { items: [done] }));
  await expect.poll(() => callsTo(page, "notifyWhenUnfocused")).toEqual([
    ["Export finished", "Alpha_tucked.mp4\n8.6 MB, was 14.3 MB", "a"],
  ]);
  await expect(page.locator("#qactions").getByRole("button", { name: "Copy file" })).toBeVisible();

  await press(page, "copy-file", "a");
  await expect.poll(() => callsTo(page, "copyFile")).toEqual([[RESULT]]);
  // the bar shows the copy the notification made, like one made from the bar
  await expect(page.locator("#qactions").getByRole("button", { name: "Copied" })).toBeVisible();

  await press(page, "show-in-folder", "a");
  await expect.poll(() => callsTo(page, "openOutputFolder")).toEqual([[RESULT]]);
});

test("the buttons still work once the export has left the list, and do nothing for an export they never named", async ({ page }) => {
  await open(page, fixtureFor([{ items: [running] }, { items: [done] }], { items: [] }));
  await expect.poll(() => callsTo(page, "notifyWhenUnfocused")).toHaveLength(1);
  await expect(page.locator("#qbar")).toBeHidden();

  await press(page, "copy-file", "a");
  await expect.poll(() => callsTo(page, "copyFile")).toEqual([[RESULT]]);
  await expect(page.locator(".toast", { hasText: "File copied to clipboard." })).toBeVisible();
  await press(page, "show-in-folder", "a");
  await expect.poll(() => callsTo(page, "openOutputFolder")).toEqual([[RESULT]]);

  await press(page, "copy-file", "someone-else");
  await press(page, "show-in-folder", "someone-else");
  await page.waitForTimeout(200);
  expect(await callsTo(page, "copyFile")).toHaveLength(1);
  expect(await callsTo(page, "openOutputFolder")).toHaveLength(1);
});

test("a batch of several videos keeps its count and has no buttons", async ({ page }) => {
  const second = { ...done, id: "b", source: "Bravo.mp4", result_path: "C:\\videos\\Bravo_tucked.mp4" };
  await open(page, fixtureFor([{ items: [running, { ...second, state: "pending" }] }], { items: [done, second] }));
  await expect.poll(() => callsTo(page, "notifyWhenUnfocused")).toEqual([["Exports finished", "2 videos saved."]]);
});
