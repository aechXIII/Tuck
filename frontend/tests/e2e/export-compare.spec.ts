import { expect, test, type Page } from "@playwright/test";

import { healthyBackendFixture, installFakeBackend } from "../fixtures/fake-backend";

const VIDEO = "C:\\videos\\Replay.mp4";

async function open(page: Page, compare?: unknown): Promise<void> {
  const fixture = healthyBackendFixture();
  fixture.startup.files = [VIDEO];
  fixture.responses.probeFile = { ok: true, data: { duration: 12, width: 1920, height: 1080, fps: 30, has_audio: true, file_size: 15_000_000 } };
  fixture.responses.createPlan = { ok: true, data: { video_bitrate_kbps: 1200, segment_count: 1, selected_duration: 12 } };
  if (compare !== undefined) fixture.responses.makeComparePreview = compare;
  await page.setViewportSize({ width: 1240, height: 800 });
  await installFakeBackend(page, fixture);
  await page.goto("/");
  await expect(page.locator(".tl-segment")).toHaveCount(1);
}

const sent = (page: Page, method: string): Promise<unknown[]> =>
  page.evaluate(
    (name) => (window.__tuckFakeBackendCalls ?? []).filter((call) => call.method === name).map((call) => call.args[0]),
    method,
  );

test("Compare asks for a piece of the export at the playhead and shows the line", async ({ page }) => {
  await open(page, { ok: true, url: "https://media.test/compare.mp4", start: 0, seconds: 3, width: 1920, height: 1080 });
  const button = page.locator("#btn-compare");
  await expect(button).toBeEnabled();
  await expect(button).toHaveAttribute("aria-pressed", "false");

  await button.click();

  await expect(button).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("#export-compare")).toBeVisible();
  await expect(page.locator("#export-compare .lc-label-original")).toHaveText("Original");
  await expect(page.locator("#export-compare-name")).toHaveText(/^Export · \d+(\.\d)? MB$/);
  await expect.poll(async () => (await sent(page, "makeComparePreview")).length).toBe(1);
  const [request] = (await sent(page, "makeComparePreview")) as Array<{ plan: Record<string, unknown>; at: number }>;
  expect(request!.at).toBe(0);
  expect(request!.plan).toMatchObject({ source: VIDEO });
  // the test media never loads, so the piece is still on its way
  await expect(page.locator("#export-compare-stage")).toHaveText("Making preview");

  await button.click();
  await expect(button).toHaveAttribute("aria-pressed", "false");
  await expect(page.locator("#export-compare")).toBeHidden();
  await expect.poll(async () => (await sent(page, "cancelComparePreview")).length).toBe(1);
});

test("Compare waits while exports run", async ({ page }) => {
  await open(page, { ok: false, code: "EXPORT_RUNNING", error: "Tuck makes the preview once the exports finish." });
  await page.locator("#btn-compare").click();
  await expect(page.locator("#export-compare-stage")).toHaveText("After export");
});

test("what Compare is waiting for sits under the export's name, wherever the line is", async ({ page }) => {
  await open(page, { ok: false, code: "EXPORT_RUNNING", error: "Tuck makes the preview once the exports finish." });
  await page.locator("#btn-compare").click();
  const stage = page.locator("#export-compare-stage");
  await expect(stage).toHaveText("After export");

  const place = () =>
    page.evaluate(() => {
      const box = (id: string) => document.getElementById(id)!.getBoundingClientRect();
      const name = box("export-compare-name");
      const words = box("export-compare-stage");
      return { gap: words.top - name.bottom, rightEdges: Math.abs(words.right - name.right) };
    });
  const before = await place();
  expect(before.gap).toBeGreaterThanOrEqual(0);
  expect(before.gap).toBeLessThanOrEqual(8);
  expect(before.rightEdges).toBeLessThan(1);

  await page.locator("#export-compare-divider").focus();
  await page.keyboard.press("Home");
  expect(await place()).toEqual(before);
});

test("a failed piece names the reason under the stage", async ({ page }) => {
  await open(page, { ok: false, code: "failed", error: "The encoder couldn’t start." });
  await page.locator("#btn-compare").click();
  await expect(page.locator("#export-compare-stage")).toHaveText("Couldn’t make the preview" + "The encoder couldn’t start.");
  await expect(page.locator("#export-compare-stage small")).toHaveText("The encoder couldn’t start.");
});

test("Lossless cut has nothing to compare and turns Compare off", async ({ page }) => {
  await open(page, { ok: true, url: "https://media.test/compare.mp4", start: 0, seconds: 3, width: 1920, height: 1080 });
  await page.locator("#btn-compare").click();
  await expect(page.locator("#export-compare")).toBeVisible();

  await page.locator('.task-tab[data-action-value="2"]').click();

  await expect(page.locator("#btn-compare")).toBeHidden();
  await expect(page.locator("#export-compare")).toBeHidden();
  await expect(page.locator("#btn-compare")).toHaveAttribute("aria-pressed", "false");
});

test("Upscale's label has no size", async ({ page }) => {
  await open(page, { ok: true, url: "https://media.test/compare.mp4", start: 0, seconds: 3, width: 3840, height: 2160 });
  await page.locator('.task-tab[data-action-value="1"]').click();
  await page.locator("#btn-compare").click();
  await expect(page.locator("#export-compare-name")).toHaveText("Export");
});
