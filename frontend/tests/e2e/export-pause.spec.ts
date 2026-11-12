import { expect, test, type Page } from "@playwright/test";
import { healthyBackendFixture, installFakeBackend } from "../fixtures/fake-backend";

const A = "C:\\videos\\Alpha.mp4";
const B = "C:\\videos\\Bravo.mp4";

interface PauseWindow {
  __paused?: boolean;
}

const running = { id: "a", source: "Alpha.mp4", source_path: A, state: "running", progress: 42, status_text: "Encoding",
  progress_info: { stage: "encoding", percent: 42, fps: 92, eta_seconds: 18 } };
const waiting = { id: "b", source: "Bravo.mp4", source_path: B, state: "pending" };

// like the backend: Pause names the running export "Paused" and the queue says it is held
async function open(page: Page): Promise<void> {
  await page.setViewportSize({ width: 1240, height: 800 });
  const fixture = healthyBackendFixture();
  fixture.startup.files = [A, B];
  fixture.responses.probeFile = { ok: true, data: { duration: 12, width: 1920, height: 1080, fps: 30, has_audio: true, file_size: 15_000_000 } };
  await installFakeBackend(page, fixture);
  await page.addInitScript(([runningItem, waitingItem]) => {
    const state = window as unknown as PauseWindow;
    state.__paused = false;
    const client = window.tuckBackendClient;
    if (!client) return;
    client.getQueueState = async () => ({ ok: true, value: {
      paused: state.__paused,
      items: [{ ...runningItem, status_text: state.__paused ? "Paused" : "Encoding" }, waitingItem],
    } }) as never;
    const set = (method: "pauseExports" | "continueExports", paused: boolean) => async () => {
      window.__tuckFakeBackendCalls?.push({ method, args: [] });
      state.__paused = paused;
      return { ok: true, value: {} } as never;
    };
    client.pauseExports = set("pauseExports", true);
    client.continueExports = set("continueExports", false);
  }, [running, waiting] as const);
  await page.goto("/");
  await expect(page.locator(".clip")).toHaveCount(2);
}

const calls = (page: Page) => page.evaluate(() => (window.__tuckFakeBackendCalls ?? [])
  .map((call) => call.method).filter((method) => method === "pauseExports" || method === "continueExports"));

test("Pause holds the running export where it is, and the bar, the row and the Library say so", async ({ page }) => {
  await open(page);
  await expect(page.locator("#qfps")).toContainText("92");
  await page.locator("#qstatus").click();
  const pause = page.locator("#btn-pause");
  await expect(pause).toHaveText("Pause");
  await expect(pause).toBeEnabled();
  const width = await pause.evaluate((button) => button.getBoundingClientRect().width);

  await pause.click();
  await expect(pause).toHaveText("Resume");
  expect(await pause.evaluate((button) => button.getBoundingClientRect().width)).toBe(width);
  await expect(page.locator(".exports-row.running .exports-detail")).toHaveText("Paused at 42%");
  await expect(page.locator(".exports-row.running")).toHaveClass(/paused-export/);
  await expect(page.locator("#qfps")).toHaveText("Paused");
  await expect(page.locator("#qbar")).toHaveClass(/export-paused/);
  // the percent shows once, beside the name, and Paused takes the middle of its column
  await expect(page.locator("#qpct")).toHaveText("42%");
  await expect(page.locator("#qleft")).toBeHidden();
  const middle = (box: { y: number; height: number } | null) => (box ? box.y + box.height / 2 : NaN);
  expect(Math.abs(middle(await page.locator("#qfps").boundingBox()) - middle(await page.locator("#qstatus").boundingBox()))).toBeLessThanOrEqual(1);
  await expect(page.locator("#qstatus")).toHaveAttribute("aria-label", /^Paused Alpha\.mp4/);
  await expect(page.locator(".clip", { hasText: "Alpha.mp4" })).toContainText("Paused · 42%");
  await expect(page.locator(".exports-row", { hasText: "Bravo.mp4" })).toContainText("Waiting");

  await pause.click();
  await expect(pause).toHaveText("Pause");
  await expect(page.locator("#qfps")).toContainText("92");
  await expect(page.locator("#qleft")).toContainText("left");
  await expect(page.locator("#qbar")).not.toHaveClass(/export-paused/);
  expect(await calls(page)).toEqual(["pauseExports", "continueExports"]);
});
