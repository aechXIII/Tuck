import { expect, test, type Page } from "@playwright/test";

import { healthyBackendFixture, installFakeBackend } from "../fixtures/fake-backend";

const VIDEO = "C:\\videos\\Harbour walk.mp4";

// what a run before this one kept for the video: two pieces and a marker
const KEPT = {
  version: 1,
  segments: [{ start: 1, end: 4 }, { start: 6, end: 9 }],
  activeSegment: 0,
  crop: null,
  cropAspect: "off",
  rotation: 0,
  flipHorizontal: false,
  flipVertical: false,
  sizingMode: "fit",
  transformOverride: false,
  transformIntentTouched: false,
  markers: [2],
  audio: null,
};

async function open(page: Page, kept: object | null): Promise<void> {
  await page.setViewportSize({ width: 1240, height: 800 });
  const fixture = healthyBackendFixture();
  fixture.startup.files = [VIDEO];
  fixture.responses.loadSavedEdits = { ok: true, edits: kept };
  fixture.responses.probeFile = {
    ok: true,
    data: { duration: 12, width: 1920, height: 1080, fps: 30, has_audio: true, file_size: 15_000_000 },
  };
  await installFakeBackend(page, fixture);
  await page.goto("/");
  await expect(page.locator(".clip")).toHaveCount(1);
}

const calls = (page: Page, method: string): Promise<unknown[][]> =>
  page.evaluate(
    (name) =>
      (window.__tuckFakeBackendCalls ?? []).filter((call) => call.method === name).map((call) => call.args as unknown[]),
    method,
  );

test("a video added again gets its kept edits back, and Undo takes them away", async ({ page }) => {
  await open(page, KEPT);
  await expect(page.locator(".tl-segment")).toHaveCount(2);
  expect(await calls(page, "loadSavedEdits")).toEqual([[VIDEO]]);
  await expect(page.locator("#btn-undo")).toHaveAttribute("aria-label", "Undo restore edits");
  await page.locator("#btn-undo").click();
  await expect(page.locator(".tl-segment")).toHaveCount(1);
});

test("an edit is kept a moment later", async ({ page }) => {
  await open(page, null);
  await expect(page.locator(".tl-segment")).toHaveCount(1);
  const ruler = (await page.locator("#sequence-ruler").boundingBox())!;
  await page.mouse.click(ruler.x + ruler.width * 0.5, ruler.y + ruler.height / 2);
  await page.getByRole("button", { name: "Split at playhead" }).click();
  await expect(page.locator(".tl-segment")).toHaveCount(2);
  await expect.poll(async () => (await calls(page, "saveEdits")).length).toBeGreaterThan(0);
  const [path, edits] = (await calls(page, "saveEdits")).at(-1)! as [string, { segments: unknown[] }];
  expect(path).toBe(VIDEO);
  expect(edits.segments).toHaveLength(2);
});

test("Clear saved edits starts the video fresh and keeps nothing", async ({ page }) => {
  await open(page, KEPT);
  await expect(page.locator(".tl-segment")).toHaveCount(2);
  await page.locator(".clip").first().click({ button: "right" });
  const clear = page.getByRole("menuitem", { name: "Clear saved edits" });
  await expect(clear).toBeEnabled();
  await clear.click();
  await expect(page.locator(".tl-segment")).toHaveCount(1);
  await expect.poll(async () => (await calls(page, "saveEdits")).at(-1)?.[1]).toBeNull();
  await expect(page.locator("#btn-undo")).toHaveAttribute("aria-label", "Undo clear saved edits");
});

test("Settings has a switch for it, on unless turned off", async ({ page }) => {
  await open(page, null);
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await expect(page.getByRole("switch", { name: "Remember each video’s edits" })).toBeChecked();
});
