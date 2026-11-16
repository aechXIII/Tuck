import { expect, test, type Page } from "@playwright/test";

import { healthyBackendFixture, installFakeBackend, type FakeBackendFixture } from "../fixtures/fake-backend";

const VIDEO = "C:\\videos\\Replay.mp4";
const tenths = (seconds: number) => ({ ticks: String(Math.round(seconds * 10)), time_base_num: 1, time_base_den: 10 });

async function open(page: Page, options: { queue?: unknown[]; adjust?: (fixture: FakeBackendFixture) => void } = {}): Promise<void> {
  const fixture = healthyBackendFixture();
  if (options.queue) fixture.responses.getQueueState = { items: options.queue };
  fixture.startup.files = [VIDEO];
  fixture.responses.probeFile = { ok: true, data: { duration: 12, width: 1920, height: 1080, fps: 30, has_audio: true, file_size: 15_000_000 } };
  fixture.responses.createPlan = { ok: true, data: { video_bitrate_kbps: 1200, segment_count: 1, selected_duration: 12 } };
  fixture.responses.enqueueBatch = { ok: true, enqueued: ["s1", "s2"], errors: [], count: 2, rejections: [] };
  options.adjust?.(fixture);
  await page.setViewportSize({ width: 1240, height: 800 });
  await installFakeBackend(page, fixture);
  await page.goto("/");
  await expect(page.locator(".tl-segment")).toHaveCount(1);
}

// Split here on the ruler halfway, then S2 is selected
async function splitInTheMiddle(page: Page): Promise<void> {
  const ruler = (await page.locator("#sequence-ruler").boundingBox())!;
  await page.mouse.click(ruler.x + ruler.width / 2, ruler.y + ruler.height / 2, { button: "right" });
  await page.locator('#timeline-edit-menu [data-menu-action="split"]').click();
  await expect(page.locator(".tl-segment")).toHaveCount(2);
  await page.locator('.tl-segment[data-segment-index="1"]').click();
}

async function openMenu(page: Page): Promise<void> {
  await page.locator(".export-actions > summary").click();
  await expect(page.locator("#btn-all")).toBeVisible();
}

const sent = (page: Page, method: string): Promise<unknown[]> =>
  page.evaluate(
    (name) => (window.__tuckFakeBackendCalls ?? []).filter((call) => call.method === name).map((call) => call.args[0]),
    method,
  );

test("the segment lines head the menu only for a timeline of several segments", async ({ page }) => {
  await open(page);
  await openMenu(page);
  await expect(page.locator("#btn-segment")).toBeHidden();
  await expect(page.locator("#btn-each")).toBeHidden();
  await expect(page.locator("#export-video-sep")).toBeHidden();
  await page.locator(".export-actions > summary").click();

  await splitInTheMiddle(page);
  await openMenu(page);
  await expect(page.locator("#btn-segment")).toHaveText("Compress segment S2");
  await expect(page.locator("#btn-each")).toHaveText("Compress as 2 files");
  await expect(page.locator("#btn-each")).toHaveAttribute("data-tip", /^One file per segment, \d+(\.\d)? MB each$/);
  await expect(page.locator("#export-video-sep")).toBeVisible();
  // this video's lines come first, then every video, then a GIF
  const order = await page.locator(".export-actions-menu > :visible").evaluateAll((items) => items.map((item) => item.id || item.className));
  expect(order.slice(0, 5)).toEqual(["btn-segment", "btn-each", "export-video-sep", "btn-all", "export-actions-sep"]);
});

test("as files adds one export per segment with the same settings", async ({ page }) => {
  await open(page);
  await splitInTheMiddle(page);
  await openMenu(page);
  await page.locator("#btn-each").click();

  await expect.poll(async () => (await sent(page, "enqueueBatch")).length).toBe(1);
  const [requests] = (await sent(page, "enqueueBatch")) as Array<Array<Record<string, unknown>>>;
  expect(requests!.map((request) => request["segment_part"])).toEqual([1, 2]);
  const [first, second] = requests!;
  // both carry the whole timeline, so the backend cuts each part from the same edit
  expect((first!["segments"] as unknown[]).length).toBe(2);
  expect({ ...first, segment_part: 0 }).toEqual({ ...second, segment_part: 0 });
  expect(first).toMatchObject({ source: VIDEO });
  expect(first).not.toHaveProperty("expected_size_bytes");
  await expect(page.locator(".export-actions")).not.toHaveAttribute("open", "");
  await expect(page.locator(".toast.err")).toHaveCount(0);
});

test("the selected segment goes out alone from the menu and from its right-click menu", async ({ page }) => {
  await open(page);
  await splitInTheMiddle(page);
  await openMenu(page);
  await page.locator("#btn-segment").click();
  await expect.poll(async () => (await sent(page, "enqueueBatch")).length).toBe(1);

  const s1 = (await page.locator('.tl-segment[data-segment-index="0"]').boundingBox())!;
  await page.mouse.click(s1.x + s1.width / 3, s1.y + s1.height / 2, { button: "right" });
  const menu = page.locator("#timeline-edit-menu");
  // Delete and Ripple delete stay last
  const actions = await menu.locator("[data-menu-action]").evaluateAll((items) => items.map((item) => (item as HTMLElement).dataset.menuAction));
  expect(actions.slice(-3)).toEqual(["export-segment", "remove", "ripple"]);
  await menu.getByRole("menuitem", { name: "Compress segment" }).click();

  await expect.poll(async () => (await sent(page, "enqueueBatch")).length).toBe(2);
  const batches = (await sent(page, "enqueueBatch")) as Array<Array<Record<string, unknown>>>;
  expect(batches.map((batch) => batch.map((request) => request["segment_part"]))).toEqual([[2], [1]]);
});

test("one segment has no export of its own on right-click", async ({ page }) => {
  await open(page);
  const s1 = (await page.locator('.tl-segment[data-segment-index="0"]').boundingBox())!;
  await page.mouse.click(s1.x + s1.width / 3, s1.y + s1.height / 2, { button: "right" });
  await expect(page.locator("#timeline-edit-menu")).toBeVisible();
  await expect(page.locator('#timeline-edit-menu [data-menu-action="export-segment"]')).toHaveCount(0);
});

test("Upscale names its lines with its own verb and has no size per file", async ({ page }) => {
  await open(page);
  await page.locator('.task-tab[data-action-value="1"]').click();
  await splitInTheMiddle(page);
  await openMenu(page);
  await expect(page.locator("#btn-segment")).toHaveText("Upscale segment S2");
  await expect(page.locator("#btn-each")).toHaveText("Upscale as 2 files");
  await expect(page.locator("#btn-each")).toHaveAttribute("data-tip", "One file per segment");
});

test("segments waiting in Exports leave the whole video free to export", async ({ page }) => {
  const part = (n: number, state: string) => ({ id: `s${n}`, source: `S${n} · Replay.mp4`, source_path: VIDEO, state, segment_part: n, output: `Replay_S${n}_tucked.mp4` });
  await open(page, { queue: [part(1, "running"), part(2, "pending")] });

  // the queue bar names the running segment once Exports has been read
  await expect(page.locator("#qstatus")).toContainText("S1 · Replay.mp4");
  await expect(page.locator("#btn-one")).toHaveText("Compress this video");
  await expect(page.locator("#btn-one")).toBeEnabled();
});

test("Lossless cut plans each segment alone and exports it with that plan", async ({ page }) => {
  const analysis = {
    work_id: "scan", status: "ready", progress: 1, coverage_end: tenths(12), keyframes: [0, 2, 4, 6, 8, 10].map(tenths), issue: null,
    analysis: { duration: tenths(12), frame_duration: { ticks: "1", time_base_num: 1, time_base_den: 30 }, exact_available: false,
      exact_reason: "", issues: [], version: "1", streams: [] },
  };
  // the test backend plans encodes only; a cut plan here keeps each requested segment, and its
  // fingerprint names the part it was made for
  await page.addInitScript(() => {
    let client: { createPlan: (request: Record<string, unknown>) => Promise<unknown> } | undefined;
    Object.defineProperty(window, "tuckBackendClient", {
      configurable: true,
      get: () => client,
      set: (value) => {
        client = value;
        const create = value.createPlan.bind(value);
        value.createPlan = async (request: Record<string, unknown>) => {
          if (request["operation"] !== "cut") return create(request);
          const part = Number(request["segment_part"] ?? 0);
          const segments = (request["segments"] as unknown[]).map((range) => ({ requested: range, resolved: range, start_kind: "at_start",
            end_frames_moved: 0, audio_source: null, audio_output: null, audio_packet_count: 0, copied: null }));
          return { ok: true, value: { data: { operation: "cut", precision: "keyframes", container: "mp4", include_audio: true,
            output_path: "C:/videos/Replay_cut.mp4", exported_duration: { ticks: "120", time_base_num: 1, time_base_den: 10 },
            estimated_bytes: 15_000_000, fingerprint: String(part).repeat(64).slice(0, 64), issues: [], exact_available: false,
            exact_reason: "", unverified: [], tracks: [], chapter_count: 0,
            source_identity: { path: String(request["source"]), size: 15_000_000, mtime_ns: "1", signature: "b".repeat(64) }, segments } } };
        };
      },
    });
  });
  await open(page, {
    adjust: (fixture) => {
      fixture.responses.getCutAnalysis = analysis;
      fixture.responses.analyzeCut = analysis;
      fixture.responses.enqueueWithOptions = { item_id: "cut" };
    },
  });
  await page.locator('.task-tab[data-action-value="2"]').click();
  await splitInTheMiddle(page);
  await openMenu(page);
  await expect(page.locator("#btn-segment")).toHaveText("Export segment S2");
  await expect(page.locator("#btn-each")).toHaveText("Export as 2 files");
  await expect(page.locator("#btn-each")).toBeEnabled();
  await page.locator("#btn-each").click();

  await expect.poll(async () => (await sent(page, "enqueueWithOptions")).length).toBe(2);
  const added = (await sent(page, "enqueueWithOptions")) as Array<Record<string, unknown>>;
  expect(added.map((request) => [request["segment_part"], request["plan_fingerprint"]])).toEqual([
    [1, "1".repeat(64)],
    [2, "2".repeat(64)],
  ]);
  expect(added.every((request) => (request["segments"] as unknown[]).length === 2)).toBe(true);
  await expect(page.locator(".toast.err")).toHaveCount(0);
});
