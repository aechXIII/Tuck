import { expect, test, type Page } from "@playwright/test";

import { healthyBackendFixture, installFakeBackend } from "../fixtures/fake-backend";
import { fixtureEngineScript } from "../fixtures/fixture-engine";
import { answerMixes, mixAnswers, newestMixRequest } from "../fixtures/native-mix";

const VIDEO = "C:\\media\\Recording.mkv";
const WAVEFORM = "data:image/svg+xml," + encodeURIComponent(
  '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="24"><path d="M20 4v16M60 2v20" stroke="white"/></svg>',
);

type Fixture = ReturnType<typeof healthyBackendFixture>;

async function open(
  page: Page,
  audioStreamCount: number | undefined,
  waveform = WAVEFORM,
  native = false,
  setUp: (fixture: Fixture) => void = () => undefined,
): Promise<void> {
  const fixture = healthyBackendFixture();
  fixture.responses.pickFiles = { ok: true, files: [VIDEO] };
  fixture.responses.probeFile = {
    ok: true,
    data: {
      duration: 12, width: 1920, height: 1080, fps: 60, has_audio: true,
      ...(audioStreamCount === undefined ? {} : { audio_stream_count: audioStreamCount }),
    },
  };
  fixture.responses.getWaveform = { ok: true, url: waveform, token: "waveform-token" };
  fixture.responses.getMediaUrl = { ok: true, url: "", token: "media-token" };
  fixture.responses.getThumbnail = { ok: true, thumbnail: "" };
  fixture.responses.releaseMediaToken = { ok: true };
  setUp(fixture);
  await page.setViewportSize({ width: 1440, height: 900 });
  await installFakeBackend(page, fixture);
  // this spec's own shell stand-in, so the native version runs in every e2e run
  if (native) await page.addInitScript({ content: fixtureEngineScript({ nativePreview: "engine" }) });
  await page.goto("/");
  if (native) await answerMixes(page, 12);
  await page.locator("#btn-add").click();
}

// the newest export request the page asked the backend to plan
async function lastPlanRequest(page: Page): Promise<Record<string, unknown> | null> {
  return page.evaluate(() => {
    const calls = (window.__tuckFakeBackendCalls ?? []).filter((call) => call.method === "createPlan");
    const last = calls[calls.length - 1];
    return last ? (last.args[0] as Record<string, unknown>) : null;
  });
}

test("each of a video's audio tracks has a timeline row with its own waveform", async ({ page }) => {
  await open(page, 3);

  const rows = page.locator("#source-extra-tracks .seq-row");
  await expect(rows).toHaveCount(2);
  await expect(rows.locator(".seq-track-name")).toHaveText(["Source audio 2", "Source audio 3"]);
  await expect(rows.nth(1).locator(".audio-waveform").first()).toHaveCSS("mask-image", `url("${WAVEFORM}")`);
  const asked = await page.evaluate(() =>
    (window.__tuckFakeBackendCalls ?? [])
      .filter((call) => call.method === "getWaveform")
      .map((call) => call.args),
  );
  expect(asked).toEqual(expect.arrayContaining([[expect.any(String)], [expect.any(String), 1], [expect.any(String), 2]]));

  // the other tracks follow the video's segments, like the first one
  const ruler = (await page.locator("#sequence-ruler").boundingBox())!;
  await page.mouse.click(ruler.x + ruler.width * 0.4, ruler.y + ruler.height / 2);
  await page.getByRole("button", { name: "Split at playhead" }).click();
  await expect(page.locator("#source-audio-lane .seq-audio-clip")).toHaveCount(2);
  await expect(rows.nth(0).locator(".seq-audio-clip")).toHaveCount(2);
});

test("multitrack preview asks for each exact audio stream and reports unavailable audio", async ({ page }) => {
  test.skip(process.env.TUCK_E2E_NATIVE_PREVIEW === "engine", "the native player plays the sound in its own mix, so the page plays none");
  await open(page, 2);
  await expect.poll(() => page.evaluate(() => (window.__tuckFakeBackendCalls ?? [])
    .filter((call) => call.method === "getMediaUrl" && call.args.length === 2)
    .map((call) => call.args))).toEqual([[VIDEO, 0], [VIDEO, 1]]);
  await expect(page.locator("#source-audio-preview-status")).toContainText("Could not preview source audio");
});

test("the native player gets every audio track in its mix and the page says when it can't play them", async ({ page }) => {
  await open(page, 2, WAVEFORM, true);
  await page.locator("#insp-tab-edit").click();
  const status = page.locator("#source-audio-preview-status");

  // the engine reads each stream from the file itself, so the page asks for no stream links
  await expect.poll(() => newestMixRequest(page)).toMatchObject({
    source: VIDEO, source_audio_extra_tracks: [{ muted: false, gain_db: 0 }],
  });
  await expect.poll(() => mixAnswers(page)).toEqual({ asked: 1, playing: 1 });
  expect(await page.evaluate(() => (window.__tuckFakeBackendCalls ?? [])
    .filter((call) => call.method === "getMediaUrl" && call.args.length === 2).length)).toBe(0);
  await expect(status).toBeHidden();

  // the engine plays on its own clock when the device takes no sound, and the page says so
  await page.evaluate(() => { window.__fixtureEngine!.sound = { state: "unavailable", error: "No speaker is playing the sound." }; });
  await page.locator("#btn-play").click();
  await expect(status).toHaveText("The preview plays without sound. No speaker is playing the sound. Export still works.");
  await page.locator("#btn-play").click();
  await expect(page.locator("#btn-play")).not.toHaveClass(/playing/);
  // while it plays the line is written once, not on every status
  const writes = await status.evaluate((element) => new Promise<number>((done) => {
    let count = 0;
    const watch = new MutationObserver((changes) => { count += changes.length; });
    watch.observe(element, { childList: true, characterData: true, subtree: true });
    (document.getElementById("btn-play") as HTMLButtonElement).click();
    setTimeout(() => { watch.disconnect(); done(count); }, 600);
  }));
  expect(writes).toBe(0);
  await page.locator("#btn-play").click();

  // the message belongs to the video, so it leaves with it
  await page.getByRole("button", { name: "Remove Recording.mkv" }).click();
  await expect(status).toBeHidden();
});

test("an empty waveform response leaves the mixer responsive and does not retry itself", async ({ page }) => {
  await open(page, 2, "");
  await page.locator("#insp-tab-edit").click({ timeout: 3000 });
  await page.locator("#audio-track-mixer").getByRole("button", { name: "Mute Source audio 2", exact: true }).click({ timeout: 3000 });
  await expect(page.locator("#source-extra-tracks .seq-row")).toHaveClass(/muted/);
  expect(await page.evaluate(() => (window.__tuckFakeBackendCalls ?? []).filter((call) => call.method === "getWaveform").length)).toBeLessThan(10);
});

test("a muted track is left out of the export and the mute can be undone", async ({ page }) => {
  await open(page, 3);

  const mute = page.getByRole("button", { name: "Mute Source audio 2", exact: true });
  await mute.click();
  const unmute = page.getByRole("button", { name: "Unmute Source audio 2", exact: true }).first();
  await expect(unmute).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("#source-extra-tracks .seq-row").first()).toHaveClass(/muted/);
  await expect.poll(() => lastPlanRequest(page).then((request) => request?.source_audio_extra_tracks))
    .toEqual([{ muted: true, gain_db: 0 }, { muted: false, gain_db: 0 }]);

  await expect(page.locator("#btn-undo")).toHaveAttribute("aria-label", "Undo mute track");
  await page.locator("#btn-undo").click();
  await expect(page.getByRole("button", { name: "Mute Source audio 2", exact: true }).first())
    .toHaveAttribute("aria-pressed", "false");
});

test("the Inspector mixer lists every source track before added audio", async ({ page }) => {
  await open(page, 3);
  await page.locator("#insp-tab-edit").click();

  const mixer = page.locator("#audio-track-mixer");
  await expect(mixer.locator(".mixer-name")).toHaveText(["Source audio", "Source audio 2", "Source audio 3"]);
  await expect(mixer.locator(".mixer-track-code")).toHaveText(["A1", "A2", "A3"]);

  await mixer.getByRole("button", { name: "Mute Source audio 3", exact: true }).click();
  await expect(page.locator("#source-extra-tracks .seq-row").nth(1)).toHaveClass(/muted/);

  const gain = mixer.locator(".mixer-row[data-mixer-id='source:1'] .mixer-gain");
  await gain.fill("-6");
  await expect.poll(() => lastPlanRequest(page).then((request) => request?.source_audio_extra_tracks))
    .toEqual([{ muted: false, gain_db: -6 }, { muted: true, gain_db: 0 }]);
});

test("a video with one audio track shows no extra rows and sends no track settings", async ({ page }) => {
  await open(page, undefined);
  await expect(page.locator("#source-audio-lane .seq-audio-clip")).toHaveCount(1);
  await expect(page.locator("#source-extra-tracks .seq-row")).toHaveCount(0);
  await expect.poll(() => lastPlanRequest(page)).not.toBeNull();
  expect(await lastPlanRequest(page)).not.toHaveProperty("source_audio_extra_tracks");
});

test("a lossless cut keeps every track, so their mute buttons step aside", async ({ page }) => {
  await open(page, 2);
  await page.getByRole("button", { name: "Lossless cut", exact: true }).click();
  const mute = page.locator("#source-extra-tracks .seq-track-mute");
  await expect(mute).toBeDisabled();
  await expect(mute).toBeHidden();
  await expect(page.locator("#source-extra-tracks .seq-row")).not.toHaveClass(/muted/);
});

// a Medal recording: everything on the first track, then the same sounds again on their own
const CHECKED = { ok: true, tracks: [null, "in_mix", "silent", null] };
const muteButton = (page: Page, track: number) =>
  page.locator("#source-extra-tracks .seq-track-mute").nth(track - 2);

test("tracks the first one already holds, and silent ones, start muted and say why", async ({ page }) => {
  await open(page, 4, WAVEFORM, false, (fixture) => { fixture.responses.checkSourceTracks = CHECKED; });

  await expect(muteButton(page, 2)).toHaveAttribute("aria-pressed", "true");
  await expect(muteButton(page, 3)).toHaveAttribute("aria-pressed", "true");
  await expect(muteButton(page, 4)).toHaveAttribute("aria-pressed", "false");
  const reasons = page.locator("#source-extra-tracks .track-reason");
  await expect(reasons).toHaveText(["In Source audio", "Silent"]);
  await expect(muteButton(page, 2)).toHaveAccessibleDescription("In Source audio");
  await expect.poll(() => lastPlanRequest(page).then((request) => request?.source_audio_extra_tracks)).toEqual([
    { muted: true, gain_db: 0 },
    { muted: true, gain_db: 0 },
    { muted: false, gain_db: 0 },
  ]);
  expect(await page.evaluate(() => (window.__tuckFakeBackendCalls ?? [])
    .filter((call) => call.method === "checkSourceTracks").map((call) => call.args))).toEqual([[VIDEO]]);
  // how the video opened, not an edit to undo
  await expect(page.locator("#btn-undo")).not.toHaveAttribute("aria-label", /mute/);

  await page.locator("#insp-tab-edit").click();
  const mixer = page.locator("#audio-track-mixer");
  await expect(mixer.locator(".track-reason")).toHaveText(["In Source audio", "Silent"]);
  await mixer.getByRole("button", { name: "Unmute Source audio 2", exact: true }).click();
  await expect(muteButton(page, 2)).toHaveAttribute("aria-pressed", "false");
  await expect(page.locator("#btn-undo")).toHaveAttribute("aria-label", "Undo mute track");

  // a lossless cut copies every track, so the labels step aside with the mute buttons
  await page.getByRole("button", { name: "Lossless cut", exact: true }).click();
  await expect(reasons.first()).toBeHidden();
});

test("a video's saved edits win over the check", async ({ page }) => {
  const kept = {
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
    markers: [],
    audio: {
      enabled: true,
      sourceMuted: false,
      sourceGainDb: 0,
      extraTracks: [{ muted: false, gainDb: 0 }, { muted: false, gainDb: 0 }, { muted: true, gainDb: 0 }],
      tracks: [],
    },
  };
  await open(page, 4, WAVEFORM, false, (fixture) => {
    fixture.responses.checkSourceTracks = CHECKED;
    fixture.responses.loadSavedEdits = { ok: true, edits: kept };
  });
  await expect(page.locator(".tl-segment")).toHaveCount(2);
  await expect(muteButton(page, 2)).toHaveAttribute("aria-pressed", "false");
  await expect(muteButton(page, 4)).toHaveAttribute("aria-pressed", "true");
  // undoing the restore goes back to how the video opened, muted tracks included
  await page.locator("#btn-undo").click();
  await expect(page.locator(".tl-segment")).toHaveCount(1);
  await expect(muteButton(page, 2)).toHaveAttribute("aria-pressed", "true");
  await expect(muteButton(page, 4)).toHaveAttribute("aria-pressed", "false");
});

test("a check that fails leaves every track playing", async ({ page }) => {
  await open(page, 3, WAVEFORM, false, (fixture) => {
    fixture.responses.checkSourceTracks = { ok: false, error: "FFmpeg stopped" };
  });
  await expect.poll(() => lastPlanRequest(page).then((request) => request?.source_audio_extra_tracks))
    .toEqual([{ muted: false, gain_db: 0 }, { muted: false, gain_db: 0 }]);
  await expect(page.locator("#source-extra-tracks .track-reason")).toHaveCount(0);
});
