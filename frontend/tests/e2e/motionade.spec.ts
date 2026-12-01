import { expect, test, type Page } from "@playwright/test";

import { healthyBackendFixture, installFakeBackend } from "../fixtures/fake-backend";
import { chooseSelect } from "../fixtures/select";

const VIDEO = "C:\\videos\\Replay.mp4";

// Motionade's own profile, as the backend starts it
const QUALITY_18 = {
  profile_id: "motionade-quality-18",
  name: "Motionade - Quality 18",
  workflow: "compression",
  video_encoder: "auto_fast",
  preset: "medium",
  rate_control_method: "cq",
  cq: 18,
  crf: 18,
  two_pass: false,
  keep_audio: true,
  target_size_bytes: 20 * 1024 * 1024,
  motionade: {},
};

async function open(page: Page, available = true, compare?: unknown, progress?: unknown): Promise<void> {
  const fixture = healthyBackendFixture();
  fixture.startup.files = [VIDEO];
  fixture.responses.getSettings = { ...(fixture.responses.getSettings as object), motionade_available: available };
  fixture.responses.probeFile = { ok: true, data: { duration: 12, width: 1920, height: 1080, fps: 60, has_audio: true, file_size: 15_000_000 } };
  fixture.responses.createPlan = { ok: true, data: { video_bitrate_kbps: 1200, segment_count: 1, selected_duration: 12 } };
  if (compare !== undefined) fixture.responses.makeComparePreview = compare;
  if (progress !== undefined) fixture.responses.comparePreviewProgress = progress;
  await page.setViewportSize({ width: 1440, height: 900 });
  await installFakeBackend(page, fixture);
  await page.goto("/");
  await expect(page.locator(".tl-segment")).toHaveCount(1);
}

const plans = (page: Page): Promise<Array<Record<string, unknown>>> =>
  page.evaluate(() =>
    (window.__tuckFakeBackendCalls ?? [])
      .filter((call) => call.method === "createPlan")
      .map((call) => call.args[0] as Record<string, unknown>),
  );

async function chooseMotionade(page: Page): Promise<void> {
  await page.locator("#wf-m").click();
  const exportTab = page.locator("#insp-tab-export");
  if ((await exportTab.getAttribute("aria-pressed")) !== "true") await exportTab.click();
  await expect(page.locator("#motionade-panels")).toBeVisible();
}

test("a build without Motionade's engine has no Motionade task", async ({ page }) => {
  await open(page, false);
  await expect(page.locator("#wf-m")).toBeHidden();
  await expect(page.locator("#wf-c")).toBeVisible();
});

test("where the engine can't run, Media tools says why", async ({ page }) => {
  const fixture = healthyBackendFixture();
  fixture.responses.getSettings = {
    ...(fixture.responses.getSettings as object),
    motionade_available: false,
    motionade_note: "Motionade needs a processor with AVX2, which most Intel Core processors from 2013 on and AMD processors from 2015 on have.",
  };
  await page.setViewportSize({ width: 1440, height: 900 });
  await installFakeBackend(page, fixture);
  await page.goto("/");
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await page.getByRole("button", { name: "Media tools", exact: true }).click();
  const row = page.locator('[data-setting="motionade-engine"]');
  await expect(row).toContainText("Not available");
  await expect(row).toContainText("needs a processor with AVX2");
});

test("with the engine ready, Media tools says so", async ({ page }) => {
  await open(page);
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await page.getByRole("button", { name: "Media tools", exact: true }).click();
  await expect(page.locator('[data-setting="motionade-engine"]')).toContainText("Ready");
});

test("Motionade is a fourth task with its own stages, frame rates and words", async ({ page }) => {
  await open(page);
  await chooseMotionade(page);

  await expect(page.locator("#wf-m")).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("#btn-one")).toHaveText("Export this video");
  // Compress's own Frame blending gives way to Motionade's
  await expect(page.locator("#frame-blending-panel")).toBeHidden();
  await expect(page.locator("#motionade-fps-note")).toHaveText("Set by Frame blending");
  await expect(page.locator("#motionade-rates")).toContainText("Recorded60 fps");
  await expect(page.locator("#m-rate-made")).toHaveText("1200 fps");
  await expect(page.locator("#m-rate-pre")).toHaveText("Off");
  await expect(page.locator("#m-rate-out")).toHaveText("60 fps");
  await expect(page.locator("#export-summary-detail")).not.toContainText("fps");

  await expect.poll(async () => (await plans(page)).some((plan) => plan["motionade"])).toBe(true);
  const plan = (await plans(page)).filter((entry) => entry["motionade"]).at(-1)!;
  expect(plan).not.toHaveProperty("frame_blending");
  expect(plan["motionade"]).toMatchObject({
    interpolation: { enabled: true, fps: 1200, speed: "medium", tuning: "weak" },
    pre_blend: { enabled: false },
    blend: { enabled: true, amount: 1 },
  });
});

test("header words turn a stage on and off, and a change to an off stage turns it on", async ({ page }) => {
  await open(page);
  await chooseMotionade(page);
  const act = page.locator("#m-preblend-act");
  await expect(act).toHaveText("Turn on");

  await act.click();
  await expect(page.locator("#m-preblend-panel")).toHaveAttribute("open", "");
  await expect(act).toHaveText("Turn off");
  await expect(page.locator("#m-rate-pre")).toHaveText("900 fps");

  await act.click();
  await expect(page.locator("#m-rate-pre")).toHaveText("Off");
  // the rows are dimmed, not locked: changing one wakes the stage
  await page.locator("#m-pre-frames").fill("5");
  await expect(act).toHaveText("Turn off");
  await expect.poll(async () => {
    const last = (await plans(page)).at(-1)?.["motionade"] as { pre_blend?: { enabled: boolean; frames: number } } | undefined;
    return last?.pre_blend;
  }).toEqual({ enabled: true, fps: 900, frames: 5, weighting: "gaussian" });
});

test("Pre-blend and Frame blending offer the same weightings", async ({ page }) => {
  await open(page);
  await chooseMotionade(page);
  const names = ["Equal", "Vegas", "Gaussian", "Gaussian, newest", "Gaussian, oldest", "Triangular", "Ascending", "Descending"];
  await expect(page.locator("#m-pre-weighting option")).toHaveText(names);
  await expect(page.locator("#m-blend-weighting option")).toHaveText(names);

  await page.locator("#m-preblend-act").click();
  await chooseSelect(page, page.locator(".export-setting-line:has(#m-pre-weighting) button:not(.m-term)"), "gaussian_oldest");
  await page.locator("#m-blend-panel > summary .m-stage-name").click();
  await chooseSelect(page, page.locator(".export-setting-line:has(#m-blend-weighting) button:not(.m-term)"), "gaussian_newest");
  await expect.poll(async () => {
    const last = (await plans(page)).at(-1)?.["motionade"] as { pre_blend: { weighting: string }; blend: { weighting: string } } | undefined;
    return [last?.pre_blend.weighting, last?.blend.weighting];
  }).toEqual(["gaussian_oldest", "gaussian_newest"]);
});

test("Deduplication's threshold is Auto's until one is typed, and Auto again once cleared", async ({ page }) => {
  await open(page);
  await chooseMotionade(page);
  const panel = page.locator("#m-dedup-panel");
  await panel.locator(":scope > summary .m-stage-name").click();
  const threshold = panel.getByLabel("Threshold", { exact: true });
  const dedup = async () => ((await plans(page)).at(-1)?.["motionade"] as { deduplication: { mode: string; threshold: number } }).deduplication;
  await expect(threshold).toHaveValue("");
  await expect(threshold).toHaveAttribute("placeholder", "Set by Auto · 0.001");
  await expect(panel.getByRole("radio")).toHaveCount(0);
  await threshold.fill("0.004");
  await threshold.press("Enter");
  await expect.poll(dedup).toMatchObject({ mode: "custom", threshold: 0.004 });
  await panel.locator(":scope > summary .m-stage-name").click();
  await expect(panel.locator("#m-dedup-sum")).toHaveText("Threshold 0.004");
  await panel.locator(":scope > summary .m-stage-name").click();
  await threshold.fill("");
  await threshold.press("Enter");
  await expect.poll(async () => (await dedup()).mode).toBe("auto");
  await expect(threshold).toHaveValue("");
});

test("GPU search follows Speed until it is set, and needs the graphics card", async ({ page }) => {
  await open(page);
  await chooseMotionade(page);
  await page.locator("#m-interp-panel > summary .m-stage-name").click();
  const search = page.locator("#m-gpu-search");
  const speed = page.getByRole("combobox", { name: "Speed", exact: true });
  await expect(search).toBeChecked();
  await speed.click();
  await page.getByRole("option", { name: "Fast", exact: true }).click();
  await expect(search).not.toBeChecked();
  await speed.click();
  await page.getByRole("option", { name: /^Medium/ }).click();
  await expect(search).toBeChecked();
  expect((await plans(page)).at(-1)?.["motionade"]).not.toHaveProperty("interpolation.gpu_search");

  await search.click();
  await expect(search).not.toBeChecked();
  await expect.poll(async () => {
    const last = (await plans(page)).at(-1)?.["motionade"] as { interpolation?: { gpu_search?: boolean } } | undefined;
    return last?.interpolation?.gpu_search;
  }).toBe(false);

  await page.getByRole("switch", { name: "Use the graphics card", exact: true }).click();
  await expect(search).toBeDisabled();
  await expect(search).not.toBeChecked();
});

test("Interpolated fps takes a multiple, and its error waits until the field is left", async ({ page }) => {
  const fixture = healthyBackendFixture();
  fixture.startup.files = [VIDEO];
  fixture.holdMethods = ["createPlan"];
  fixture.responses.getSettings = { ...(fixture.responses.getSettings as object), motionade_available: true };
  fixture.responses.probeFile = { ok: true, data: { duration: 12, width: 1920, height: 1080, fps: 240, has_audio: true, file_size: 15_000_000 } };
  await page.setViewportSize({ width: 1440, height: 900 });
  await installFakeBackend(page, fixture);
  await page.goto("/");
  await expect(page.locator(".tl-segment")).toHaveCount(1);
  let answered = 0;
  const answer = async (reply: Record<string, unknown>): Promise<void> => {
    const pending = (await plans(page)).slice(answered);
    answered += pending.length;
    await page.evaluate(({ count, reply }) => {
      for (let n = 0; n < count; n += 1) window.__tuckReleaseHeld?.("createPlan", reply);
    }, { count: pending.length, reply });
  };
  const fine = { ok: true, data: { video_bitrate_kbps: 1200, segment_count: 1, selected_duration: 12 } };
  const WRONG = "Interpolated fps must be at least the recording's 240 fps. Raise Interpolated fps.";
  await chooseMotionade(page);
  await answer(fine);
  await page.locator("#m-interp-panel > summary .m-stage-name").click();
  const field = page.locator("#m-fps");
  const equals = page.locator("#m-fps-equals");
  const error = page.locator("#m-error");

  await field.fill("20x");
  await expect(equals).toHaveText("4800 fps");
  await expect(page.locator("#m-rate-made")).toHaveText("4800 fps");
  await expect(page.locator("#m-interp-sum")).toHaveText("SVP · 20x · 4800 fps");
  await expect.poll(async () => (await plans(page)).at(-1)?.["motionade"]).toMatchObject({ interpolation: { multiple: 20 } });
  await answer(fine);

  // the reply to a value still being typed waits for Enter
  await field.fill("100");
  await expect(equals).toHaveText("0.42x");
  await expect.poll(async () => (await plans(page)).length).toBeGreaterThan(answered);
  await answer({ ok: false, error: WRONG, details: { field: "motionade" } });
  await expect(page.locator("#m-rate-made")).toHaveText("100 fps");
  await expect(error).toBeHidden();
  await field.press("Enter");
  await expect(error).toHaveText(WRONG);
  // under the row it is about, not below every panel
  const below = await page.evaluate(() => document.getElementById("m-fps")!.closest(".export-setting-line")!.nextElementSibling?.id);
  expect(below).toBe("m-error");

  // once shown, it goes as soon as the typed value works
  await field.fill("1200");
  await expect(equals).toHaveText("5x");
  await expect.poll(async () => (await plans(page)).length).toBeGreaterThan(answered);
  await answer(fine);
  await expect(error).toBeHidden();
  const sent = (await plans(page)).at(-1)?.["motionade"] as { interpolation: Record<string, unknown> };
  expect(sent.interpolation).not.toHaveProperty("multiple");

  // text it can't read says what to type once left; an empty field goes back to the last rate
  await field.fill("abc");
  await expect(error).toBeHidden();
  await field.blur();
  await expect(error).toHaveText("Type a frame rate, like 1200, or a multiple of the recording, like 20x.");
  await field.fill("");
  await field.blur();
  await expect(field).toHaveValue("1200");
  await expect(error).toBeHidden();
});

test("a setting's name opens its help", async ({ page }) => {
  await open(page);
  await chooseMotionade(page);
  await page.locator("#m-interp-panel > summary .m-stage-name").click();

  await page.locator('#m-interp-panel [data-help="gpu"]').click();

  await expect(page.locator("#m-help")).toBeVisible();
  await expect(page.locator("#m-help-title")).toHaveText("Use the graphics card");
  // the name sits in the switch's label, which it must not flip
  await expect(page.locator("#m-gpu")).toBeChecked();
});

test("a setting's help closes on Esc, a second click or a scroll, never by moving away", async ({ page }) => {
  await open(page);
  await chooseMotionade(page);
  await page.locator("#m-interp-panel > summary .m-stage-name").click();
  const term = page.locator('#m-interp-panel [data-help="gpu"]');
  const help = page.locator("#m-help");

  await term.click();
  await page.mouse.move(5, 5);
  await expect(help).toBeVisible();
  await expect(term).toHaveAttribute("aria-expanded", "true");
  await page.keyboard.press("Escape");
  await expect(help).toBeHidden();
  await expect(term).toHaveAttribute("aria-expanded", "false");

  await term.click();
  await expect(help).toBeVisible();
  await term.click();
  await expect(help).toBeHidden();

  await term.click();
  await expect(help).toBeVisible();
  // placed once under its name, it would float away from it
  await page.locator("#motionade-panels").evaluate((panels) => {
    let box: Element | null = panels;
    while (box && box.scrollHeight <= box.clientHeight) box = box.parentElement;
    box?.dispatchEvent(new Event("scroll"));
  });
  await expect(help).toBeHidden();
});

test("the preview offers the motion alone or the export's real encode", async ({ page }) => {
  await open(page, true, { ok: true, url: "https://media.test/piece.mp4", start: 0, seconds: 3, width: 1920, height: 1080 });
  await chooseMotionade(page);
  const compare = page.locator("#btn-compare");
  await expect(compare).toHaveAttribute("aria-label", "Compare with Motionade");
  await compare.click();
  const motion = page.getByRole("button", { name: "Motion", exact: true });
  const size = page.locator('#export-compare-view [data-view="size"]');
  const status = page.locator("#export-compare-stage");
  await expect(page.locator("#export-compare-name")).toBeHidden();
  await expect(size).toHaveText("10 MB");
  await expect(size).toHaveAttribute("aria-pressed", "true");
  const pieces = () =>
    page.evaluate(() =>
      (window.__tuckFakeBackendCalls ?? [])
        .filter((call) => call.method === "makeComparePreview")
        .map((call) => Boolean((call.args[0] as { encoded?: boolean }).encoded)),
    );
  await expect.poll(pieces).toEqual([false, true]);
  const span = page.locator("#compare-band .compare-band-span");
  // the test media never loads, so say the waiting picture is ready
  const loaded = async () => {
    await expect.poll(async () => {
      for (const id of ["#export-compare-video", "#export-compare-video-next"]) await page.locator(id).dispatchEvent("canplay");
      return status.isHidden();
    }).toBe(true);
  };
  await loaded();
  await expect(span).toHaveAttribute("data-state", "encoded");

  // the size only changes the encode, so the frames aren't made again
  await page.locator("#sz-slider").fill("25");
  await expect(size).toHaveText("25 MB");
  await expect.poll(pieces).toEqual([false, true, true]);
  await expect(status).toHaveText("Encoding at 25 MB");
  await loaded();

  // the motion alone needs no encoding, so a new size waits until it is asked for
  const box = await size.boundingBox();
  await motion.click();
  await expect(motion).toHaveAttribute("aria-pressed", "true");
  expect(await size.boundingBox()).toEqual(box);
  await page.locator("#sz-slider").fill("50");
  await page.waitForTimeout(800);
  expect(await pieces()).toEqual([false, true, true]);
  await size.click();
  await expect.poll(pieces).toEqual([false, true, true, true]);

  await page.locator("#m-preblend-act").click();
  await expect.poll(async () => (await pieces()).filter((encoded) => !encoded).length).toBe(2);

  await compare.click();
  await expect(page.locator("#compare-band")).toBeHidden();
  await expect(page.locator("#export-compare-view")).toBeHidden();
});

test("Motionade's preview shows its count and can be stopped and made again", async ({ page }) => {
  const fixture = healthyBackendFixture();
  fixture.startup.files = [VIDEO];
  fixture.responses.getSettings = { ...(fixture.responses.getSettings as object), motionade_available: true };
  fixture.responses.probeFile = { ok: true, data: { duration: 12, width: 1920, height: 1080, fps: 60, has_audio: true, file_size: 15_000_000 } };
  fixture.responses.createPlan = { ok: true, data: { video_bitrate_kbps: 1200, segment_count: 1, selected_duration: 12 } };
  fixture.holdMethods = ["makeComparePreview"];
  fixture.responses.comparePreviewProgress = { piece: 1, start: 3, seconds: 3, chunk_seconds: 3, made: 45, total: 180, still_url: null, chunks: [], rendering: true };
  await page.setViewportSize({ width: 1440, height: 900 });
  await installFakeBackend(page, fixture);
  await page.goto("/");
  await expect(page.locator(".tl-segment")).toHaveCount(1);
  await chooseMotionade(page);
  const stage = page.locator("#export-compare-stage");
  const calls = (method: string) =>
    page.evaluate((name) => (window.__tuckFakeBackendCalls ?? []).filter((call) => call.method === name).length, method);

  await page.locator("#btn-compare").click();
  await expect(stage).toContainText("Making preview · 45 of 180 frames");
  // the ruler shows where the piece is and how much of it is made: 3 s of 12, a quarter filled
  const band = page.locator("#compare-band");
  const span = band.locator(".compare-band-span");
  await expect(span).toHaveCount(1);
  await expect(span).toHaveAttribute("data-state", "making");
  expect(await span.evaluate((part) => (part as HTMLElement).style.left)).toBe("25%");
  expect(await span.evaluate((part) => (part as HTMLElement).style.width)).toBe("25%");
  expect(await span.locator("i").evaluate((fill) => (fill as HTMLElement).style.width)).toBe("25%");
  // with room beside the words, Stop stays on their line
  const onOneLine = await stage.evaluate((element) => {
    const words = element.querySelector("span")!.getBoundingClientRect();
    const stop = element.querySelector("button")!.getBoundingClientRect();
    return stop.left >= words.right && stop.top < words.bottom;
  });
  expect(onOneLine).toBe(true);

  await stage.getByRole("button", { name: "Stop" }).click();
  await expect(stage).toContainText("Preview stopped");
  await expect(band).toBeHidden();
  await expect.poll(() => calls("cancelComparePreview")).toBe(1);
  await page.waitForTimeout(800);
  expect(await calls("makeComparePreview")).toBe(1);

  await stage.getByRole("button", { name: "Make preview" }).click();
  await expect.poll(() => calls("makeComparePreview")).toBe(2);
  await expect(stage.getByRole("button", { name: "Stop" })).toBeVisible();
});

test("Motionade starts with its own profile on the GPU at quality level 18", async ({ page }) => {
  const fixture = healthyBackendFixture();
  fixture.startup.files = [VIDEO];
  fixture.responses.getSettings = {
    ...(fixture.responses.getSettings as object),
    motionade_available: true,
    last_task: "motionade",
    last_compress_profile_id: "small",
    profiles: [
      { ...QUALITY_18 },
      { profile_id: "other", name: "Other", workflow: "compression", video_encoder: "libx264", preset: "fast", target_size_bytes: 50 * 1024 * 1024 },
      { profile_id: "small", name: "Small", workflow: "compression", video_encoder: "libx264", preset: "slow", target_size_bytes: 20 * 1024 * 1024 },
    ],
  };
  fixture.responses.probeFile = { ok: true, data: { duration: 12, width: 1920, height: 1080, fps: 60, has_audio: true, file_size: 15_000_000 } };
  fixture.responses.createPlan = { ok: true, data: { video_bitrate_kbps: 1200, segment_count: 1, selected_duration: 12 } };
  await page.setViewportSize({ width: 1440, height: 900 });
  await installFakeBackend(page, fixture);
  await page.goto("/");
  await expect(page.locator("#wf-m")).toHaveAttribute("aria-pressed", "true");

  await expect.poll(async () => (await plans(page)).some((plan) => plan["motionade"])).toBe(true);
  const last = async () => (await plans(page)).filter((plan) => plan["motionade"]).at(-1);
  expect(await last()).toMatchObject({ video_encoder: "auto_fast", rate_control_method: "cq", cq: 18, two_pass: false });

  // Compress keeps its own profile, and coming back starts Motionade the same way
  await page.locator("#wf-c").click();
  await expect.poll(async () => (await plans(page)).at(-1)).toMatchObject({ preset: "slow", video_encoder: "libx264" });
  await page.locator("#wf-m").click();
  await expect.poll(async () => (await plans(page)).at(-1)).toMatchObject({ video_encoder: "auto_fast", cq: 18 });
});

test("while Compare shows Motionade's piece, playback begun inside it repeats it", async ({ page }) => {
  // the test video has no media, so its clock and play state are kept here
  await page.addInitScript(() => {
    type Clocked = HTMLMediaElement & { mockPlaying?: boolean; mockTime?: number };
    HTMLMediaElement.prototype.play = function (this: Clocked) {
      this.mockPlaying = true;
      this.dispatchEvent(new Event("play"));
      return Promise.resolve();
    };
    HTMLMediaElement.prototype.pause = function (this: Clocked) {
      this.mockPlaying = false;
      this.dispatchEvent(new Event("pause"));
    };
    Object.defineProperty(HTMLMediaElement.prototype, "paused", {
      get(this: Clocked) {
        return !this.mockPlaying;
      },
    });
    Object.defineProperty(HTMLMediaElement.prototype, "currentTime", {
      get(this: Clocked) {
        return this.mockTime ?? 0;
      },
      set(this: Clocked, value: number) {
        this.mockTime = value;
      },
    });
  });
  await open(page, true, { ok: true, url: "https://media.test/piece.mp4", start: 4, seconds: 3, width: 1920, height: 1080 });
  await chooseMotionade(page);
  const clock = (time?: number) =>
    page.evaluate((value) => {
      const video = document.getElementById("vid") as HTMLVideoElement;
      if (value !== undefined) video.currentTime = value;
      return video.currentTime;
    }, time);
  await clock(4);
  await page.locator("#btn-compare").click();
  await expect(page.locator("#compare-band .compare-band-span")).toHaveCount(1);
  await expect(page.locator("#compare-band .compare-band-span")).toHaveAttribute("data-state", /quick|encoded/);

  await page.locator("#btn-play").click();
  await expect(page.locator("#btn-play")).toHaveClass(/playing/);
  await clock(5);
  await clock(6.99);
  await expect.poll(() => clock()).toBe(4);
  await expect(page.locator("#btn-play")).toHaveClass(/playing/);

  // moving away ends the loop, so reaching the end again plays on
  await clock(10);
  await page.waitForTimeout(300);
  await clock(6.99);
  await page.waitForTimeout(300);
  expect(await clock()).toBe(6.99);
});

test("the preview goes on past its first chunk, and Stop keeps what is made", async ({ page }) => {
  const chunk = (index: number) => ({ index, start: 3 + index * 3, seconds: 3, url: `https://media.test/${index}.mp4` });
  await open(
    page,
    true,
    { ok: true, url: "https://media.test/0.mp4", start: 3, seconds: 3, width: 1920, height: 1080 },
    { piece: 1, start: 3, seconds: 9, chunk_seconds: 3, made: 450, total: 540, still_url: null, chunks: [chunk(0), chunk(1)], rendering: true },
  );
  await chooseMotionade(page);
  await page.locator("#btn-compare").click();
  const stage = page.locator("#export-compare-stage");
  await expect(stage).toContainText("Making more · 6 of 9 s");
  // two chunks are ready and the third is half made
  const spans = page.locator("#compare-band .compare-band-span");
  await expect(spans).toHaveCount(3);
  await expect(spans.nth(2)).toHaveAttribute("data-state", "making");
  expect(await spans.nth(2).locator("i").evaluate((fill) => (fill as HTMLElement).style.width)).toBe("50%");

  await stage.getByRole("button", { name: "Stop" }).click();
  await expect.poll(() => page.evaluate(() => (window.__tuckFakeBackendCalls ?? []).filter((call) => call.method === "stopComparePreview").length)).toBe(1);
  await expect(spans).toHaveCount(2);
  await expect(page.locator("#btn-compare")).toHaveAttribute("aria-pressed", "true");
});

test("a quality level starts on the motion alone and is encoded only when asked for", async ({ page }) => {
  const fixture = healthyBackendFixture();
  fixture.startup.files = [VIDEO];
  fixture.responses.getSettings = {
    ...(fixture.responses.getSettings as object),
    motionade_available: true,
    last_task: "motionade",
    profiles: [{ ...QUALITY_18 }],
  };
  fixture.responses.probeFile = { ok: true, data: { duration: 12, width: 1920, height: 1080, fps: 60, has_audio: true, file_size: 15_000_000 } };
  fixture.responses.createPlan = { ok: true, data: { video_bitrate_kbps: 1200, segment_count: 1, selected_duration: 12 } };
  fixture.responses.makeComparePreview = { ok: true, url: "https://media.test/piece.mp4", start: 0, seconds: 3, width: 1920, height: 1080 };
  await page.setViewportSize({ width: 1440, height: 900 });
  await installFakeBackend(page, fixture);
  await page.goto("/");
  await expect(page.locator("#wf-m")).toHaveAttribute("aria-pressed", "true");
  const exportTab = page.locator("#insp-tab-export");
  if ((await exportTab.getAttribute("aria-pressed")) !== "true") await exportTab.click();
  const pieces = () =>
    page.evaluate(() =>
      (window.__tuckFakeBackendCalls ?? [])
        .filter((call) => call.method === "makeComparePreview")
        .map((call) => Boolean((call.args[0] as { encoded?: boolean }).encoded)),
    );

  await page.locator("#btn-compare").click();
  const motion = page.getByRole("button", { name: "Motion", exact: true });
  const level = page.locator('#export-compare-view [data-view="size"]');
  await expect(level).toHaveText("CQ 18");
  await expect(motion).toHaveAttribute("aria-pressed", "true");
  await expect.poll(pieces).toEqual([false]);
  await page.waitForTimeout(800);
  expect(await pieces()).toEqual([false]);

  await level.click();
  await expect(level).toHaveAttribute("aria-pressed", "true");
  await expect.poll(pieces).toEqual([false, true]);
});

test("the 4 key chooses Motionade", async ({ page }) => {
  await open(page);
  await page.locator("body").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("4");
  await expect(page.locator("#wf-m")).toHaveAttribute("aria-pressed", "true");
});

const callsOf = (page: Page, method: string): Promise<unknown[][]> =>
  page.evaluate((name) => (window.__tuckFakeBackendCalls ?? []).filter((call) => call.method === name).map((call) => call.args as unknown[]), method);

async function openForImport(page: Page, answer: Record<string, unknown>, more: Record<string, unknown> = {}): Promise<void> {
  const fixture = healthyBackendFixture();
  fixture.startup.files = [VIDEO];
  fixture.responses.getSettings = { ...(fixture.responses.getSettings as object), motionade_available: true };
  fixture.responses.probeFile = { ok: true, data: { duration: 12, width: 1920, height: 1080, fps: 60, has_audio: true, file_size: 15_000_000 } };
  fixture.responses.createPlan = { ok: true, data: { video_bitrate_kbps: 1200, segment_count: 1, selected_duration: 12 } };
  fixture.responses.pickImportFile = { ok: true, path: "C:\\recipes\\cs_premiere.ini" };
  fixture.responses.importMotionadeSettings = answer;
  Object.assign(fixture.responses, more);
  await page.setViewportSize({ width: 1440, height: 900 });
  await installFakeBackend(page, fixture);
  await page.goto("/");
  await expect(page.locator(".tl-segment")).toHaveCount(1);
}

test("Import settings reads a smoothie recipe, names it on the card and counts what changed", async ({ page }) => {
  await openForImport(page, {
    ok: true,
    source: "smoothie",
    file: "cs_premiere.ini",
    settings: {
      interpolation: { enabled: true, fps: 1200, speed: "medium", tuning: "smooth", gpu: true, half_size: false, gpu_search: false, algorithm: 13 },
      blend: { enabled: true, amount: 1.05, weighting: "vegas", gamma: 1, custom_weights: [0.025, 0.05, 0.05, 0.025], rate: { num: 60, den: 1 } },
      deduplication: { enabled: false, mode: "auto", threshold: 0.001, range: 2 },
    },
    changes: ["Color grading isn't in Tuck yet, so it's off."],
  });

  // every task can import a file, and only Motionade finds settings on this computer
  await page.locator("#prof-pick").click();
  await expect(page.locator("#prof-import")).toBeVisible();
  await expect(page.locator("#prof-find")).toBeHidden();
  await page.keyboard.press("Escape");

  await chooseMotionade(page);
  await page.locator("#prof-pick").click();
  await page.locator("#prof-import").click();
  await expect(page.locator("#prof-name")).toHaveText("cs_premiere.ini");
  // what changed is counted, and named in the tooltip
  const sub = page.locator("#prof-sub");
  await expect(sub).toHaveText("From smoothie · 1 changed");
  await expect(sub).toHaveAttribute("title", "Color grading isn't in Tuck yet, so it's off.");
  // Save as profile takes the place of the card's Discard and Save
  const actions = page.locator("#prof-changed");
  await expect(actions.getByRole("button", { name: "Discard" })).toBeHidden();
  await expect(page.locator("#prof-import-note")).toBeHidden();
  expect((await callsOf(page, "pickImportFile")).at(-1)).toEqual(["profile-settings"]);
  expect((await callsOf(page, "importMotionadeSettings")).at(-1)).toEqual(["C:\\recipes\\cs_premiere.ini"]);
  await expect.poll(async () => ((await plans(page)).at(-1)?.["motionade"] as { blend?: { custom_weights: number[] } } | undefined)?.blend?.custom_weights)
    .toEqual([0.025, 0.05, 0.05, 0.025]);

  // Save as profile offers the recipe's name
  await actions.getByRole("button", { name: "Save as profile" }).click();
  await expect(page.locator("#sp-name")).toHaveValue("cs_premiere");
});

test("Import settings reads a Tuck export back", async ({ page }) => {
  await openForImport(page, {
    ok: true,
    source: "tuck",
    file: "Replay_motionade.mp4",
    settings: { interpolation: { enabled: true, fps: 600, speed: "medium", tuning: "smooth", gpu: true, half_size: false } },
    changes: [],
  });
  await chooseMotionade(page);
  await page.locator("#prof-pick").click();
  await page.locator("#prof-import").click();
  await expect(page.locator("#prof-name")).toHaveText("Replay_motionade.mp4");
  await expect(page.locator("#prof-sub")).toHaveText("From a Tuck export");
});

test("a file that isn't smoothie's or blur's says so in the card", async ({ page }) => {
  await openForImport(page, { ok: false, error: "notes.ini isn't a smoothie recipe or a blur config." });
  await chooseMotionade(page);
  await page.locator("#prof-pick").click();
  await page.locator("#prof-import").click();
  await expect(page.locator("#prof-import-note")).toHaveText("notes.ini isn't a smoothie recipe or a blur config.");
  await expect(page.locator("#prof-import-save")).toBeHidden();
  await expect(page.locator("#prof-sub")).not.toContainText("From smoothie");
});

// a shell that hands the page its drag events, the way Tauri does while files are over the window
async function fakeDragShell(page: Page): Promise<(event: string, payload: unknown) => Promise<void>> {
  await page.addInitScript(() => {
    const callbacks = new Map<number, (event: unknown) => void>();
    const listeners: Record<string, number[]> = {};
    let next = 1;
    Reflect.set(window, "__TAURI_INTERNALS__", {
      metadata: { currentWindow: { label: "main" }, currentWebview: { windowLabel: "main", label: "main" } },
      transformCallback: (callback: (event: unknown) => void) => {
        const id = next++;
        callbacks.set(id, callback);
        return id;
      },
      invoke: async (command: string, args: { event?: string; handler?: number }) => {
        if (command === "platform_capabilities") {
          return {
            platform: "windows", architecture: "x86_64", customTitleBar: true, sendToIntegration: true, publicCli: true,
            automaticUpdater: true, hardwareAcceleration: true, fileDragOut: true, packaged: false, nativePreview: "off",
          };
        }
        if (command === "plugin:event|listen" && args.event && args.handler) (listeners[args.event] ??= []).push(args.handler);
        return 1;
      },
    });
    Reflect.set(window, "shellDragEvent", (event: string, payload: unknown) => {
      for (const id of listeners[event] ?? []) callbacks.get(id)?.({ event, id: 1, payload });
    });
  });
  return async (event, payload) => {
    await page.evaluate(([name, data]) => (Reflect.get(window, "shellDragEvent") as (event: string, payload: unknown) => void)(name, data), [event, payload] as const);
  };
}

test("a recipe dropped on Tuck opens Motionade and imports it", async ({ page }) => {
  const shell = await fakeDragShell(page);
  await openForImport(page, {
    ok: true,
    source: "smoothie",
    file: "cs_premiere.ini",
    settings: {
      interpolation: { enabled: true, fps: 1200, speed: "medium", tuning: "smooth", gpu: true, half_size: false, gpu_search: false, algorithm: 13 },
      blend: { enabled: true, amount: 1.05, weighting: "vegas", gamma: 1, custom_weights: [0.025, 0.05, 0.05, 0.025], rate: { num: 60, den: 1 } },
      deduplication: { enabled: false, mode: "auto", threshold: 0.001, range: 2 },
    },
    changes: [],
  });
  const recipe = "H:\\smoothie-rs\\recipes\\cs_premiere.ini";
  const position = { x: 400, y: 300 };
  const title = page.locator("#drag-overlay h2");

  // the overlay says what letting go does, from the names the shell gives as the drag comes in
  await shell("tauri://drag-enter", { paths: [recipe], position });
  await expect(page.locator("#drag-overlay")).toHaveClass(/\bshow\b/);
  await expect(title).toHaveText("Drop to import settings");
  await shell("tauri://drag-drop", { paths: [recipe], position });
  await expect(page.locator("#wf-m")).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("#prof-name")).toHaveText("cs_premiere.ini");
  await expect(page.locator("#prof-sub")).toHaveText("From smoothie");
  expect(await callsOf(page, "importMotionadeSettings")).toEqual([[recipe]]);
  // the recipe isn't a video, and nothing says it was skipped
  await expect(page.locator("#clips .clip")).toHaveCount(1);
  await expect(page.locator(".toast")).toHaveCount(0);

  await shell("tauri://drag-enter", { paths: [recipe, "C:\\videos\\Lobby.mp4"], position });
  await expect(title).toHaveText("Drop videos or audio anywhere");
  await shell("tauri://drag-leave", {});
});

test("Find smoothie and blur settings lists what it found and makes profiles of the checked ones", async ({ page }) => {
  const found = (name: string, file: string, where: string, extra: Record<string, unknown> = {}) => ({
    tool: "smoothie", name, where, file, path: `H:\\smoothie-rs\\recipes\\${file}`, changes: [], imported: false, ...extra,
  });
  await openForImport(page, { ok: false, error: "unused" }, {
    findMotionadeSettings: { ok: true, found: [
      found("Smoothie CS VEGAS", "cs_vegas.ini", "Send To", { changes: ["Frame blending's 600 fps is more than Tuck exports, so it blends to 480 fps."] }),
      found("Smoothie AIM 60fps", "aim to 60.ini", "Send To"),
      found("recipe", "recipe.ini", "smoothie's folder", { imported: true }),
      { tool: "blur", name: "blur", where: "blur's settings", file: ".blur-config.cfg", path: "C:\\blur\\.blur-config.cfg", changes: [], imported: false },
    ] },
    addMotionadeProfiles: { ok: true, profile_ids: ["new-1", "new-2"] },
    getSettings: { ...(healthyBackendFixture().responses.getSettings as object), motionade_available: true, profiles: [QUALITY_18] },
  });

  // Compress has nothing to find
  await page.locator("#prof-pick").click();
  await expect(page.locator("#prof-find")).toBeHidden();
  await page.keyboard.press("Escape");

  await chooseMotionade(page);
  await page.locator("#prof-pick").click();
  await page.locator("#prof-find").click();
  const menu = page.locator("#prof-menu");
  await expect(menu).toBeVisible();
  const options = page.locator("#prof-options");
  await expect(options).toHaveAttribute("aria-multiselectable", "true");
  await expect(options.locator(".profile-group-head")).toHaveText(["smoothie", "blur"]);
  const row = (name: string) => options.getByRole("option", { name });
  await expect(row("Smoothie CS VEGAS")).toHaveAccessibleDescription("Send To · cs_vegas.ini · 1 setting changes");
  await expect(row("recipe")).toHaveAccessibleDescription("Imported · recipe.ini");
  await expect(row("recipe")).toHaveAttribute("aria-disabled", "true");
  // the profile commands make way for the found view's own
  await expect(page.locator("#prof-import")).toBeHidden();
  const add = page.locator("#prof-found-add");
  await expect(add).toBeDisabled();
  await expect(add).toHaveText("Choose settings to import");

  await row("Smoothie CS VEGAS").click();
  // an imported one can't be checked again
  await row("recipe").click({ force: true });
  await expect(row("recipe")).toHaveAttribute("aria-selected", "false");
  // the keyboard checks a row too, and the menu stays open
  await page.locator("#prof-search").fill("blur");
  await page.keyboard.press("Enter");
  await expect(add).toHaveText("Import 2 as profiles");
  await add.click();
  expect((await callsOf(page, "addMotionadeProfiles")).at(-1)).toEqual([
    [
      { path: "H:\\smoothie-rs\\recipes\\cs_vegas.ini", name: "Smoothie CS VEGAS" },
      { path: "C:\\blur\\.blur-config.cfg", name: "blur" },
    ],
    "motionade-quality-18",
  ]);
  // back on the profiles, which now hold them
  await expect(menu).toBeVisible();
  await expect(options).not.toHaveAttribute("aria-multiselectable");
  await expect(page.locator("#prof-find")).toBeVisible();
});

const CODE = "TuckCS2MontageM17Xq2mPz9KcTb";
const FROM_CODE = {
  ok: true,
  source: "code",
  task: "motionade",
  file: "CS2 Montage",
  settings: { interpolation: { enabled: true, fps: 1800, speed: "fast", tuning: "weak", gpu: true, half_size: false } },
  changes: [],
};
const WITH_PROFILE = {
  getSettings: { ...(healthyBackendFixture().responses.getSettings as object), motionade_available: true, profiles: [QUALITY_18] },
};

test("a changed Motionade profile copies its current settings from the menu", async ({ page }) => {
  await openForImport(page, {}, { ...WITH_PROFILE, settingsCode: { ok: true, code: CODE } });
  await chooseMotionade(page);
  await page.getByRole("radio", { name: "Size", exact: true }).click();
  await page.locator("#sz-badge").fill("25");
  await page.locator("#sz-badge").dispatchEvent("change");
  await page.locator("#prof-pick").click();
  const copy = page.locator('.profile-option[data-profile-id="motionade-quality-18"] .profile-copy-code');
  await expect(copy).toHaveAccessibleName("Copy current settings for Motionade - Quality 18");
  await copy.click();
  await expect(copy).toHaveClass(/copy-confirmed/);
  const [made] = await callsOf(page, "settingsCode");
  expect(made?.[0]).toBe("motionade");
  expect(made?.[2]).toBe("Motionade - Quality 18");
  expect((made?.[1] as { interpolation?: unknown }).interpolation).toBeTruthy();
  expect(await callsOf(page, "copyText")).toEqual([[CODE]]);
});

async function pasteIntoSearch(page: Page, text: string): Promise<void> {
  await page.locator("#prof-search").evaluate((field, value) => {
    const clipboardData = new DataTransfer();
    clipboardData.setData("text/plain", value);
    field.dispatchEvent(new ClipboardEvent("paste", { bubbles: true, cancelable: true, clipboardData }));
  }, text);
}

const MONTAGE = { ...QUALITY_18, profile_id: "cs2-montage", name: "CS2 Montage" };
const WITH_MONTAGE = {
  getSettings: { ...(healthyBackendFixture().responses.getSettings as object), motionade_available: true, profiles: [QUALITY_18, MONTAGE] },
  importSettingsCode: FROM_CODE,
  addSettingsCode: { ok: true, profile_id: "cs2-montage", name: "CS2 Montage", added: true, task: "motionade", changes: [] },
  deleteProfile: { ok: true },
};

test("the card keeps the chevron in its corner and sharing lives in the menu", async ({ page }) => {
  await openForImport(page, {});
  await expect(page.locator("#prof-copy-code, #prof-paste-code")).toHaveCount(0);
  const card = await page.locator("#prof-card").boundingBox();
  const chevron = await page.locator("#prof-pick svg").boundingBox();
  expect(card!.x + card!.width - (chevron!.x + chevron!.width)).toBeLessThan(16);
  await page.locator("#prof-pick").click();
  await expect(page.locator("#prof-search")).toHaveAttribute("placeholder", "Search profiles");
  await expect(page.getByPlaceholder("Paste a settings code", { exact: true })).toBeVisible();
});

test("a Motionade code becomes a profile with the export settings in use", async ({ page }) => {
  await openForImport(page, {}, WITH_MONTAGE);
  await chooseMotionade(page);
  await page.locator("#wf-c").click();
  await page.locator("#prof-pick").click();
  await pasteIntoSearch(page, CODE);
  await expect(page.locator("#prof-menu")).toBeHidden();
  await expect(page.locator("#wf-m")).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("#prof-name")).toHaveText("CS2 Montage");
  expect(await callsOf(page, "addSettingsCode")).toEqual([[CODE, "motionade-quality-18"]]);
  await expect(page.locator(".toast").filter({ hasText: "Added CS2 Montage." })).toBeVisible();
});

test("every code in a pasted message reaches the backend", async ({ page }) => {
  await openForImport(page, {}, WITH_MONTAGE);
  await page.locator("#prof-pick").click();
  await pasteIntoSearch(page, `Old TuckBadM1abcd or try ${CODE}`);
  await expect(page.locator("#prof-name")).toHaveText("CS2 Montage");
  const sent = `TuckBadM1abcd\nTuckBadM1abcdor\n${CODE}`;
  expect(await callsOf(page, "importSettingsCode")).toEqual([[sent]]);
  expect((await callsOf(page, "addSettingsCode"))[0]?.[0]).toBe(sent);
});

test("a code for a hidden task says so in the menu and adds nothing", async ({ page }) => {
  await openForImport(page, {}, {
    ...WITH_MONTAGE,
    getSettings: { ...WITH_MONTAGE.getSettings, motionade_available: false },
    readClipboardCode: { ok: true, code: CODE },
  });
  await page.locator("body").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("Control+v");
  await expect(page.locator("#prof-code-error")).toContainText("This code is for Motionade");
  await expect(page.locator("#prof-code-input")).toHaveValue(CODE);
  await expect(page.locator("#wf-c")).toHaveAttribute("aria-pressed", "true");
  expect(await callsOf(page, "addSettingsCode")).toEqual([]);
});

test("a code pasted while editing is added without leaving Edit", async ({ page }) => {
  await openForImport(page, {}, { ...WITH_MONTAGE, readClipboardCode: { ok: true, code: CODE } });
  await page.locator("#insp-tab-edit").click();
  await page.locator("body").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("Control+v");
  await expect(page.locator("#wf-m")).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator(".toast").filter({ hasText: "Added CS2 Montage." })).toBeVisible();
  await expect(page.locator("#insp-tab-edit")).toHaveAttribute("aria-pressed", "true");
});

test("an exported profile dropped anywhere is added and goes on the card", async ({ page }) => {
  const shell = await fakeDragShell(page);
  await openForImport(page, {}, {
    ...WITH_PROFILE,
    importProfilesFromFile: { ok: true, count: 1, profile_ids: ["motionade-quality-18"] },
  });
  const file = "C:\\Downloads\\Motionade - Quality 18.json";
  const position = { x: 400, y: 300 };
  await shell("tauri://drag-enter", { paths: [file], position });
  await expect(page.locator("#drag-overlay h2")).toHaveText("Drop to import profiles");
  await shell("tauri://drag-drop", { paths: [file], position });
  await expect(page.locator("#wf-m")).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("#prof-name")).toHaveText("Motionade - Quality 18");
  await expect(page.locator(".toast").filter({ hasText: "Added Motionade - Quality 18." })).toBeVisible();
  expect(await callsOf(page, "importProfilesFromFile")).toEqual([[file]]);
  await expect(page.locator("#clips .clip")).toHaveCount(1);
});

test("a dropped file that isn't a profile says so under the card", async ({ page }) => {
  const shell = await fakeDragShell(page);
  await openForImport(page, {}, {
    importProfilesFromFile: { ok: false, error: "notes.json isn't a Tuck profile file." },
  });
  const file = "C:\\Downloads\\notes.json";
  const position = { x: 400, y: 300 };
  await shell("tauri://drag-enter", { paths: [file], position });
  await shell("tauri://drag-drop", { paths: [file], position });
  await expect(page.locator("#prof-import-note")).toHaveText("notes.json isn't a Tuck profile file.");
  await expect(page.locator(".toast")).toHaveCount(0);
});

test("dropping a profile that is already present says so", async ({ page }) => {
  const shell = await fakeDragShell(page);
  await openForImport(page, {}, {
    ...WITH_PROFILE,
    importProfilesFromFile: { ok: true, count: 0, profile_ids: ["motionade-quality-18"] },
  });
  await shell("tauri://drag-drop", { paths: ["C:\\Downloads\\Quality 18.json"], position: { x: 400, y: 300 } });
  await expect(page.locator(".toast")).toContainText("Motionade - Quality 18 is already in your profiles.");
  await expect(page.locator("#prof-name")).toHaveText("Motionade - Quality 18");
});
