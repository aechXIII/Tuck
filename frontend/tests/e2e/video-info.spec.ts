import { expect, test, type Page } from "@playwright/test";
import { healthyBackendFixture, installFakeBackend, type FakeBackendFixture } from "../fixtures/fake-backend";

const SOURCE = "C:\\media\\Replay 2026-11-23 21-04-11.mp4";

function fixture(): FakeBackendFixture {
  const result = healthyBackendFixture();
  result.startup.files = [SOURCE];
  result.responses.probeFile = {
    data: {
      duration: 12,
      width: 2560,
      height: 1440,
      fps: 300,
      video_codec: "hevc",
      bitrate_kbps: 62400,
      pixel_format: "yuv420p",
      color_range: "pc",
      color_space: "bt709",
      has_audio: true,
      audio_stream_count: 2,
      audio_streams: [
        { codec: "aac", channels: 2, sample_rate: 48000, title: "Game" },
        { codec: "aac", channels: 1, sample_rate: 48000, title: "Mic" },
      ],
    },
  };
  result.responses.getMediaUrl = { ok: false, error: "Preview codec unavailable" };
  return result;
}

async function open(page: Page, data = fixture()) {
  await installFakeBackend(page, data);
  await page.goto("/");
  await expect(page.locator("#player-bar")).toBeVisible();
}

test("Ctrl+I shows the selected video's details over the player and Escape hides them", async ({ page }) => {
  await open(page);
  const panel = page.locator("#video-info");
  await expect(panel).toBeHidden();

  await page.locator("body").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("Control+i");
  await expect(panel).toBeVisible();
  await expect(panel.locator(".video-info-name")).toHaveText("Replay 2026-11-23 21-04-11.mp4");
  await expect(panel.locator("dd")).toHaveText([
    "H.265 · 2560x1440",
    "300 fps",
    "62.4 Mbps",
    "8-bit · full range · BT.709",
    "Game · AAC · stereo · 48 kHz",
    "Mic · AAC · mono · 48 kHz",
  ]);
  // it lies inside the player, not over the panels beside it
  const stage = await page.locator("#stage").boundingBox();
  const box = await panel.boundingBox();
  expect(box && stage && box.x >= stage.x && box.y >= stage.y && box.x + box.width <= stage.x + stage.width).toBe(true);

  await page.keyboard.press("Escape");
  await expect(panel).toBeHidden();
  await page.keyboard.press("Control+i");
  await expect(panel).toBeVisible();
  await page.keyboard.press("Control+i");
  await expect(panel).toBeHidden();
});

test("the player bar's info key opens the details and stays pressed while they show", async ({ page }) => {
  await open(page);
  const button = page.locator("#btn-video-info");
  const panel = page.locator("#video-info");
  await expect(button).toBeEnabled();
  await expect(button).toHaveAttribute("aria-pressed", "false");

  await button.click();
  await expect(panel).toBeVisible();
  await expect(button).toHaveAttribute("aria-pressed", "true");
  await expect(panel.locator("dd").first()).toHaveText("H.265 · 2560x1440");

  // the key and Ctrl+I are one switch
  await page.keyboard.press("Control+i");
  await expect(panel).toBeHidden();
  await expect(button).toHaveAttribute("aria-pressed", "false");
});

test("Ctrl+I does nothing until a video is ready", async ({ page }) => {
  const data = fixture();
  data.startup.files = [];
  await installFakeBackend(page, data);
  await page.goto("/");
  await page.locator("body").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("Control+i");
  await expect(page.locator("#video-info")).toBeHidden();
  await expect(page.locator("#btn-video-info")).toBeDisabled();
});
