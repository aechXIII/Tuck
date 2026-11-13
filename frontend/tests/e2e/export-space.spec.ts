import { expect, test, type Page } from "@playwright/test";

import { healthyBackendFixture, installFakeBackend, type FakeBackendFixture } from "../fixtures/fake-backend";

const VIDEO = "C:\\videos\\Alpha.mp4";
const OTHER = "C:\\videos\\Bravo.mp4";
const MB = 1024 * 1024;
const GB = 1024 * MB;

function lowSpace(space: Record<string, unknown>) {
  return {
    ok: false,
    code: "LOW_SPACE",
    error: "Not enough space on C:",
    details: { space: { drive: "C:", folder: "C:\\videos", waiting_bytes: 0, exports: 1, ...space } },
  };
}

function fixtureWith(files: string[]): FakeBackendFixture {
  const fixture = healthyBackendFixture();
  fixture.startup.files = files;
  fixture.responses.probeFile = { ok: true, data: { duration: 12, width: 1920, height: 1080, fps: 30, has_audio: true, file_size: 15_000_000 } };
  fixture.responses.createPlan = { ok: true, data: { video_bitrate_kbps: 1200, segment_count: 1, selected_duration: 12 } };
  return fixture;
}

async function open(page: Page, fixture: FakeBackendFixture): Promise<void> {
  await page.setViewportSize({ width: 1240, height: 800 });
  await installFakeBackend(page, fixture);
  await page.goto("/");
}

const calls = (page: Page, method: string): Promise<Array<Record<string, unknown>>> =>
  page.evaluate(
    (name) => (window.__tuckFakeBackendCalls ?? []).filter((call) => call.method === name).map((call) => call.args[0] as Record<string, unknown>),
    method,
  );

test("an export that won't fit asks first, and Export anyway adds it", async ({ page }) => {
  const fixture = fixtureWith([VIDEO]);
  fixture.responseSequences = {
    enqueueWithOptions: [lowSpace({ needed_bytes: 2.4 * GB, free_bytes: 1.2 * GB }), { ok: true, item_id: "one" }],
  };
  await open(page, fixture);

  await page.locator("#btn-one").click();
  const dialog = page.getByRole("dialog", { name: "Not enough space on C:" });
  await expect(dialog).toBeVisible();
  await expect(dialog.locator("#confirm-copy")).toHaveText("This export needs about 2.4 GB, and C: has 1.2 GB free.");
  // neither answer loses anything, so Enter takes the suggested one
  await expect(dialog.getByRole("button", { name: "Change folder…" })).toBeFocused();
  expect(await calls(page, "enqueueWithOptions")).toHaveLength(1);

  await dialog.getByRole("button", { name: "Export anyway" }).click();
  await expect(dialog).toBeHidden();
  const [first, second] = await calls(page, "enqueueWithOptions");
  expect(first).not.toHaveProperty("allow_low_space");
  expect(second).toMatchObject({ source: VIDEO, allow_low_space: true });
  await expect(page.locator(".toast")).toHaveCount(0);
});

test("Change folder… makes the picked folder the export folder and exports there", async ({ page }) => {
  const fixture = fixtureWith([VIDEO]);
  fixture.responses.pickFolder = { ok: true, path: "D:\\Exports" };
  fixture.responseSequences = {
    enqueueWithOptions: [lowSpace({ needed_bytes: 600 * MB, free_bytes: 80 * MB }), { ok: true, item_id: "one" }],
  };
  await open(page, fixture);

  await page.locator("#btn-one").click();
  const dialog = page.getByRole("dialog", { name: "Not enough space on C:" });
  await expect(dialog.locator("#confirm-copy")).toHaveText("This export needs about 600 MB, and C: has 80 MB free.");
  await dialog.getByRole("button", { name: "Change folder…" }).click();

  await expect(page.locator(".toast")).toContainText("Exports now go to D:\\Exports.");
  expect(await calls(page, "saveSettings")).toContainEqual({ output_location: "folder", output_dir: "D:\\Exports" });
  const requests = await calls(page, "enqueueWithOptions");
  expect(requests).toHaveLength(2);
  // the new folder is checked again, so the answer isn't taken for granted
  expect(requests[1]).not.toHaveProperty("allow_low_space");
});

test("closing the question, or not picking a folder, adds nothing", async ({ page }) => {
  const fixture = fixtureWith([VIDEO]);
  fixture.responses.pickFolder = { ok: false, error: "No folder chosen" };
  fixture.responses.enqueueWithOptions = lowSpace({ needed_bytes: 2 * GB, free_bytes: GB });
  await open(page, fixture);
  const exportButton = page.locator("#btn-one");
  const dialog = page.getByRole("dialog", { name: "Not enough space on C:" });

  await exportButton.click();
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(exportButton).toBeFocused();

  await exportButton.click();
  await dialog.getByRole("button", { name: "Change folder…" }).click();
  await expect.poll(async () => (await calls(page, "pickFolder")).length).toBe(1);
  expect(await calls(page, "saveSettings")).not.toContainEqual(expect.objectContaining({ output_location: "folder" }));
  expect(await calls(page, "enqueueWithOptions")).toHaveLength(2);
  await expect(exportButton).toHaveText("Compress this video");
});

test("Compress all asks once for every video, counting the exports already waiting", async ({ page }) => {
  const fixture = fixtureWith([VIDEO, OTHER]);
  fixture.responseSequences = {
    enqueueBatch: [
      lowSpace({ needed_bytes: 4 * GB, free_bytes: 5 * GB, waiting_bytes: 3 * GB, exports: 2 }),
      { ok: true, enqueued: ["one", "two"], errors: [], count: 2 },
    ],
  };
  await open(page, fixture);
  await expect(page.locator(".clip")).toHaveCount(2);

  await page.locator(".export-actions > summary").click();
  await page.locator("#btn-all").click();
  const dialog = page.getByRole("dialog", { name: "Not enough space on C:" });
  await expect(dialog.locator("#confirm-copy")).toHaveText(
    "These 2 exports need about 4.0 GB. C: has 5.0 GB free, and exports already waiting for it need about 3.0 GB.",
  );
  await dialog.getByRole("button", { name: "Export anyway" }).click();

  await expect.poll(async () => (await calls(page, "enqueueBatch")).length).toBe(2);
  const answered = (await calls(page, "enqueueBatch"))[1] as unknown as Array<Record<string, unknown>>;
  expect(answered.map((request) => [request.source, request.allow_low_space])).toEqual([[VIDEO, true], [OTHER, true]]);
});

test("a Quality export sends the size its estimate found", async ({ page }) => {
  const fixture = fixtureWith([VIDEO]);
  const base = { workflow: "compression", resolution_mode: "source", fps_mode: "source", preset: "medium", audio_bitrate: 128000 };
  fixture.responses.getSettings = {
    ...(fixture.responses.getSettings as object),
    default_profile_id: "archive",
    profiles: [{ ...base, profile_id: "archive", name: "Archive", target_size_bytes: 50 * MB, video_encoder: "libx264", rate_control_method: "crf", crf: 20, two_pass: false }],
  };
  fixture.responses.getProfilesJson = (fixture.responses.getSettings as { profiles: unknown }).profiles;
  fixture.responses.estimateSize = { size_bytes: 96 * MB, video_bytes: 86 * MB, audio_bytes: 10 * MB, sampled_seconds: 3, encoder: "libx264" };
  fixture.responses.enqueueWithOptions = { ok: true, item_id: "one" };
  await open(page, fixture);

  await expect(page.locator('[data-goal-col="size"] .goal-auto')).toHaveText(/About\s*96\s*MB/);
  await page.locator("#btn-one").click();

  await expect.poll(async () => (await calls(page, "enqueueWithOptions")).length).toBe(1);
  expect((await calls(page, "enqueueWithOptions"))[0]).toMatchObject({ source: VIDEO, expected_size_bytes: 96 * MB });
});
