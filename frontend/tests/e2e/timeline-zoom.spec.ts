import { expect, test, type Page } from "@playwright/test";

import { healthyBackendFixture, installFakeBackend } from "../fixtures/fake-backend";

const VIDEO = "C:\\recordings\\Stream archive.mp4";

async function open(page: Page, duration: number): Promise<void> {
  await page.setViewportSize({ width: 1240, height: 800 });
  const fixture = healthyBackendFixture();
  fixture.startup.files = [VIDEO];
  fixture.responses.probeFile = {
    ok: true,
    data: { duration, width: 1920, height: 1080, fps: 30, has_audio: true, file_size: 900_000_000 },
  };
  await installFakeBackend(page, fixture);
  await page.goto("/");
  await expect(page.locator(".tl-segment")).toHaveCount(1);
}

// how many seconds of the video the timeline shows across its visible width
function secondsOnScreen(page: Page, duration: number): Promise<number> {
  return page.evaluate((full) => {
    const frame = document.getElementById("sequence-frame")!.getBoundingClientRect();
    const track = document.getElementById("tl-track")!.getBoundingClientRect();
    return ((frame.right - Math.max(frame.left, track.left)) / track.width) * full;
  }, duration);
}

function timeAt(page: Page, clientX: number, duration: number): Promise<number> {
  return page.evaluate(
    ({ x, full }) => {
      const track = document.getElementById("tl-track")!.getBoundingClientRect();
      return ((x - track.left) / track.width) * full;
    },
    { x: clientX, full: duration },
  );
}

test("an hour-long recording zooms in until a screen shows a few seconds", async ({ page }) => {
  await open(page, 3600);
  const slider = page.locator("#tl-zoom-slider");
  await expect(slider).toHaveValue("0");
  // the slider reaches as deep as the zoom goes, ten doublings for an hour
  expect(Number(await slider.getAttribute("max"))).toBeGreaterThan(9);

  await page.locator("body").click({ position: { x: 5, y: 5 } });
  for (let press = 0; press < 12; press += 1) await page.keyboard.press("Control+=");
  const shown = await secondsOnScreen(page, 3600);
  expect(shown).toBeGreaterThan(2);
  expect(shown).toBeLessThan(6);
  await expect(slider).toHaveAttribute("aria-valuetext", /seconds on screen$/);
  // the ruler draws only the ticks near the screen, not tens of thousands
  expect(await page.locator(".seq-tick").count()).toBeLessThan(400);
  expect(await page.locator(".seq-tick span").count()).toBeGreaterThan(1);

  // scrolling far along draws the ruler there too
  await page.locator("#sequence-frame").evaluate((frame) => { frame.scrollLeft = frame.scrollWidth / 2; });
  await expect.poll(async () => {
    const labels = await page.locator(".seq-tick span").allTextContents();
    return labels.some((label) => label.startsWith("30:") || label.startsWith("29:"));
  }).toBe(true);

  await page.keyboard.press("Control+0");
  await expect(slider).toHaveValue("0");
  expect(await secondsOnScreen(page, 3600)).toBeGreaterThan(3500);
});

test("Ctrl+wheel zooms around the pointer and a plain wheel still scrolls", async ({ page }) => {
  await open(page, 600);
  const slider = page.locator("#tl-zoom-slider");
  const track = (await page.locator("#tl-track").boundingBox())!;
  const x = track.x + track.width * 0.3;
  const y = track.y + track.height / 2;
  await page.mouse.move(x, y);
  const before = await timeAt(page, x, 600);

  await page.mouse.wheel(0, -300);
  await expect(slider).toHaveValue("0");

  await page.keyboard.down("Control");
  await page.mouse.wheel(0, -400);
  await page.keyboard.up("Control");
  await expect.poll(async () => Number(await slider.inputValue())).toBeGreaterThan(1);
  // the moment under the pointer stays under it
  expect(Math.abs((await timeAt(page, x, 600)) - before)).toBeLessThan(0.5);

  // turning back out stops at the whole video
  await page.keyboard.down("Control");
  await page.mouse.wheel(0, 4000);
  await page.keyboard.up("Control");
  await expect(slider).toHaveValue("0");
  expect(await secondsOnScreen(page, 600)).toBeGreaterThan(590);
});

// where the playhead is across the lanes in sight, which start where the track names end: 0 at
// their left edge, 1 at the frame's right edge
function playheadInView(page: Page): Promise<number> {
  return page.evaluate(() => {
    const frame = document.getElementById("sequence-frame")!.getBoundingClientRect();
    const layer = document.getElementById("seq-playhead-layer")!;
    const head = document.getElementById("seq-playhead")!.getBoundingClientRect();
    const left = frame.left + layer.offsetLeft;
    return (head.left + head.width / 2 - left) / (frame.right - left);
  });
}

test("the track names and the playhead time stay at the left while a zoomed timeline scrolls", async ({ page }) => {
  await open(page, 60);
  await page.locator("body").click({ position: { x: 5, y: 5 } });
  for (let press = 0; press < 3; press += 1) await page.keyboard.press("Control+=");
  const frame = page.locator("#sequence-frame");
  const names = () => page.evaluate(() => {
    const box = document.getElementById("sequence-frame")!.getBoundingClientRect();
    return ["video-track-head", "source-audio-head"].map((id) => {
      const head = document.getElementById(id)!.getBoundingClientRect();
      const at = document.elementFromPoint(head.left + 20, head.top + head.height / 2);
      return { offset: Math.round(head.left - box.left), onTop: !!at?.closest(`#${id}`) };
    });
  });
  const before = await names();
  await frame.evaluate((element) => { element.scrollLeft = element.scrollWidth / 2; });
  await expect.poll(() => frame.evaluate((element) => element.scrollLeft)).toBeGreaterThan(1000);
  // the names didn't move, and nothing of the lanes is drawn over them
  expect(await names()).toEqual(before);
  expect(before.every((name) => name.onTop)).toBe(true);

  // a ruler number that scrolled to the left goes under the playhead time instead of through it
  const covered = await page.evaluate(() => {
    const corner = document.getElementById("tl-corner-time")!.getBoundingClientRect();
    const under = [...document.querySelectorAll<HTMLElement>(".seq-tick span")]
      .map((label) => label.getBoundingClientRect())
      .find((label) => label.left > corner.left + 4 && label.right < corner.right - 4);
    if (!under) return "no number under the time";
    const at = document.elementFromPoint(under.left + under.width / 2, under.top + under.height / 2);
    return at?.closest("#tl-corner-time") ? "covered" : `showing over it: ${at?.className}`;
  });
  expect(covered).toBe("covered");
});

// moves the playhead as playing does: the test video has no media, so the page player gets its time
// the way a playing video reports it, and the native engine takes the skip keys
async function moveTo(page: Page, seconds: number, key: string): Promise<void> {
  if (process.env.TUCK_E2E_NATIVE_PREVIEW === "engine") {
    await page.keyboard.press(key);
    return;
  }
  await page.evaluate((time) => {
    const video = document.getElementById("vid") as HTMLVideoElement;
    video.currentTime = time;
    video.dispatchEvent(new Event("timeupdate"));
  }, seconds);
}

test("a zoomed timeline turns a page when the playhead walks past its edge, and leaves a view scrolled elsewhere alone", async ({ page }) => {
  await open(page, 60);
  await page.locator("body").click({ position: { x: 5, y: 5 } });
  for (let press = 0; press < 3; press += 1) await page.keyboard.press("Control+=");
  const shown = await secondsOnScreen(page, 60);
  expect(shown).toBeLessThan(9);
  const frame = page.locator("#sequence-frame");
  await expect.poll(() => frame.evaluate((element) => element.scrollLeft)).toBe(0);

  // three 3-second skips take the playhead past the right edge; the view turns once, and the
  // playhead carries on from near its left
  for (const seconds of [3, 6, 9]) await moveTo(page, seconds, "Shift+ArrowRight");
  await expect(page.locator("#tl-corner-time")).toHaveText(/0:09/);
  await expect.poll(() => frame.evaluate((element) => element.scrollLeft)).toBeGreaterThan(0);
  const after = await playheadInView(page);
  expect(after).toBeGreaterThan(0);
  expect(after).toBeLessThan(0.2);

  // the beginning is a page back
  await moveTo(page, 0, "Control+ArrowLeft");
  await expect.poll(() => frame.evaluate((element) => element.scrollLeft)).toBe(0);

  // a view scrolled away from the playhead stays where it was put
  await frame.evaluate((element) => { element.scrollLeft = element.scrollWidth / 2; });
  const away = await frame.evaluate((element) => element.scrollLeft);
  await moveTo(page, 3, "Shift+ArrowRight");
  await expect(page.locator("#tl-corner-time")).toHaveText(/0:03/);
  await page.waitForTimeout(200);
  expect(await frame.evaluate((element) => element.scrollLeft)).toBe(away);
});
