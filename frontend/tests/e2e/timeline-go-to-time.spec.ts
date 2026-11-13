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

test("clicking the playhead time lets you type where to go, and Escape or a click away leaves it alone", async ({ page }) => {
  await open(page);
  const time = page.locator("#tl-time-go");
  const field = page.locator("#tl-time-field");
  await expect(time).toHaveText("0:00.00");

  await time.click();
  await expect(field).toBeFocused();
  await expect(field).toHaveValue("0:00.00");
  // the whole time is selected, so typing replaces it
  expect(await field.evaluate((input: HTMLInputElement) => [input.selectionStart, input.selectionEnd])).toEqual([0, 7]);
  await expect(time).toBeHidden();

  // the editor's keys are letters in the field: an "s" here doesn't split
  await page.keyboard.type("0:12.40s");
  await expect(page.locator(".tl-segment")).toHaveCount(1);
  await page.keyboard.press("Backspace");
  await page.keyboard.press("Enter");
  await expect(field).toHaveCount(0);
  await expect(time).toHaveText("0:12.40");
  await expect(time).toBeFocused();

  // a time past the end is marked, and the field stays for a fix
  await page.keyboard.press("Enter");
  await expect(field).toBeFocused();
  await page.keyboard.type("2:00");
  await page.keyboard.press("Enter");
  await expect(field).toHaveAttribute("aria-invalid", "true");
  await expect(field).toHaveAttribute("title", "A time from 0:00.00 to 1:00.00");
  await page.keyboard.press("Backspace");
  await expect(field).not.toHaveAttribute("aria-invalid", "true");
  await page.keyboard.press("Escape");
  await expect(field).toHaveCount(0);
  await expect(time).toHaveText("0:12.40");
  await expect(time).toBeFocused();

  // clicking away is the same as Escape
  await time.click();
  await page.keyboard.type("0:30");
  await page.locator("body").click({ position: { x: 5, y: 5 } });
  await expect(field).toHaveCount(0);
  await expect(time).toHaveText("0:12.40");
});
