import { expect, test, type Page } from "@playwright/test";

import { healthyBackendFixture, installFakeBackend } from "../fixtures/fake-backend";

const VIDEO = "C:\\recordings\\Stream archive.mp4";

async function open(page: Page): Promise<void> {
  await page.setViewportSize({ width: 1240, height: 800 });
  const fixture = healthyBackendFixture();
  fixture.startup.files = [VIDEO];
  fixture.responses.probeFile = {
    ok: true,
    data: { duration: 60, width: 1920, height: 1080, fps: 30, has_audio: true, file_size: 90_000_000 },
  };
  await installFakeBackend(page, fixture);
  await page.goto("/");
  await expect(page.locator(".tl-segment")).toHaveCount(1);
}

// a point at this share of the video lane, and its middle height
async function pointAt(page: Page, share: number): Promise<{ x: number; y: number }> {
  const track = (await page.locator("#tl-track").boundingBox())!;
  return { x: track.x + track.width * share, y: track.y + track.height / 2 };
}

test("pointing at the timeline shows a line and its time on the ruler, out of the way of everything else", async ({ page }) => {
  await open(page);
  const hover = page.locator("#seq-hover");
  const time = hover.locator(".edit-preview-time");
  await expect(hover).toBeHidden();

  const middle = await pointAt(page, 0.5);
  await page.mouse.move(middle.x, middle.y);
  await expect(hover).toBeVisible();
  await expect(time).toHaveText("0:30.00");
  // the line stands where the pointer is, across the lanes, with its time on the ruler above it
  const line = (await hover.locator(".edit-preview-here").boundingBox())!;
  expect(Math.abs(line.x - middle.x)).toBeLessThan(2);
  expect(line.height).toBeGreaterThan(80);
  const ruler = (await page.locator("#sequence-ruler").boundingBox())!;
  const chip = (await time.boundingBox())!;
  expect(chip.y).toBeGreaterThanOrEqual(ruler.y - 1);
  expect(chip.y + chip.height).toBeLessThanOrEqual(ruler.y + ruler.height + 1);

  const quarter = await pointAt(page, 0.25);
  await page.mouse.move(quarter.x, quarter.y);
  await expect(time).toHaveText("0:15.00");

  // over the track names there is no time to point at
  const name = (await page.locator("#video-track-head").boundingBox())!;
  await page.mouse.move(name.x + 30, name.y + name.height / 2);
  await expect(hover).toBeHidden();

  // a pressed button is a drag or a click, which has its own feedback
  await page.mouse.move(middle.x, middle.y);
  await expect(hover).toBeVisible();
  await page.mouse.down();
  await expect(hover).toBeHidden();
  await page.mouse.move(middle.x + 40, middle.y);
  await expect(hover).toBeHidden();
  await page.mouse.up();

  // the right-click menu draws its own line, so the pointer's steps aside while it's open
  await page.mouse.click(quarter.x, quarter.y, { button: "right" });
  await expect(page.locator(".row-menu:not([hidden])")).toHaveCount(1);
  await page.mouse.move(middle.x, middle.y);
  await expect(hover).toBeHidden();
  await page.keyboard.press("Escape");
  await expect(page.locator(".row-menu:not([hidden])")).toHaveCount(0);
  await page.mouse.move(middle.x + 2, middle.y);
  await expect(hover).toBeVisible();

  // and it goes with the pointer
  await page.mouse.move(5, 5);
  await expect(hover).toBeHidden();
});
