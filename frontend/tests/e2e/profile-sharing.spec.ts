import { expect, test, type Page } from "@playwright/test";
import { healthyBackendFixture, installFakeBackend, withVideo, type FakeBackendFixture } from "../fixtures/fake-backend";

const CODE = "TuckFourKUpscaleU1SUMLKBtqRNTz";
async function open(page: Page, configure?: (fixture: FakeBackendFixture) => void, expectedName = "Discord"): Promise<void> {
  const fixture = withVideo(healthyBackendFixture());
  const base = { workflow: "compression", resolution_mode: "source", fps_mode: "source", video_encoder: "libx264", preset: "medium", audio_bitrate: 128000 };
  fixture.responses.getSettings = {
    ...(fixture.responses.getSettings as object),
    default_profile_id: "discord",
    profiles: [
      { ...base, profile_id: "discord", name: "Discord", target_size_bytes: 10 * 1048576, builtin: true },
      { ...base, profile_id: "email", name: "Email", target_size_bytes: 20 * 1048576 },
      { ...base, profile_id: "4k", name: "4K Upscale", workflow: "upscale", resolution_mode: "custom", custom_width: 3840, custom_height: 2160 },
    ],
  };
  fixture.responses.createPlan = { ok: true, data: { video_bitrate_kbps: 1200, segment_count: 1, selected_duration: 12 } };
  fixture.responses.profileSettingsCode = { ok: true, code: CODE };
  fixture.responses.settingsCode = { ok: true, code: CODE };
  configure?.(fixture);
  await page.setViewportSize({ width: 1440, height: 900 });
  await installFakeBackend(page, fixture);
  await page.goto("/");
  await expect(page.locator("#prof-name")).toHaveText(expectedName);
}

const calls = (page: Page, method: string) =>
  page.evaluate((name) => (window.__tuckFakeBackendCalls ?? []).filter((call) => call.method === name).map((call) => call.args), method);

test("the profile menu marks the profile in use", async ({ page }) => {
  await open(page);
  await page.locator("#prof-pick").click();
  await expect(page.getByRole("searchbox", { name: "Search profiles", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Manage profiles", exact: true })).toBeVisible();
  const current = page.locator('.profile-option[data-profile-id="discord"]');
  await expect(current.locator(".profile-option-use")).toHaveAttribute("aria-current", "true");
  await expect(current.locator(".profile-option-name")).toHaveCSS("font-weight", "600");
  await expect(current).toHaveCSS("background-color", "rgb(52, 53, 58)");
  await page.locator('.profile-option[data-profile-id="email"]').hover();
  await expect(current).toHaveCSS("background-color", "rgb(52, 53, 58)");
});

test("copying another profile's code confirms on its button without choosing it", async ({ page }) => {
  await open(page);
  await page.locator("#prof-pick").click();
  const copy = page.locator('.profile-option[data-profile-id="email"] .profile-copy-code');
  await copy.click();
  await expect(copy).toHaveClass(/copy-confirmed/);
  await expect(page.locator("#prof-menu")).toBeVisible();
  await expect(page.locator("#prof-sel")).toHaveValue("discord");
  expect(await calls(page, "profileSettingsCode")).toEqual([["email"]]);
  expect(await calls(page, "copyText")).toEqual([[CODE]]);
  await expect(page.locator(".toast").filter({ hasText: "Settings code copied" })).toHaveCount(0);
  await expect(page.locator("#live-status")).toHaveText("Settings code copied.");
  await expect(copy).not.toHaveClass(/copy-confirmed/, { timeout: 2500 });
});

test("a changed built-in profile copies the settings on the card and keeps Save as new", async ({ page }) => {
  await open(page);
  await page.locator("#sz-badge").fill("25");
  await page.locator("#sz-badge").dispatchEvent("change");
  await expect(page.locator("#prof-changed").getByRole("button", { name: "Save as new profile", exact: true })).toBeVisible();
  await page.locator("#prof-pick").click();
  await page.getByRole("button", { name: "Copy current settings for Discord", exact: true }).click();
  await expect.poll(() => calls(page, "settingsCode")).toHaveLength(1);
  expect(await calls(page, "profileSettingsCode")).toEqual([]);
  expect((await calls(page, "settingsCode"))[0]).toEqual(["compression", expect.objectContaining({ workflow: "compression", target_size_mb: 25 }), "Discord"]);
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Save as new profile", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Save profile as" })).toBeVisible();
});

test("a pointer copy leaves no focus ring or stuck highlight, while Tab still shows focus", async ({ page }) => {
  await open(page);
  await page.locator("#prof-pick").click();
  const row = page.locator('.profile-option[data-profile-id="email"]');
  const copy = row.locator(".profile-copy-code");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Tab");
  await page.keyboard.press("ArrowDown");
  await expect(copy).toBeFocused();
  await copy.click();
  await expect(copy).toHaveClass(/copy-confirmed/);
  await page.locator("#prof-search").hover();
  await expect(copy).toBeFocused();
  await expect(copy).toHaveCSS("box-shadow", "none");
  await expect(row).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Tab");
  await expect(copy).toBeFocused();
  await expect(copy).toHaveCSS("outline-style", "solid");
  await expect(copy).toHaveCSS("outline-width", "2px");
  await expect(copy).toHaveCSS("box-shadow", "none");
  await expect(row).toHaveCSS("background-color", "rgb(32, 32, 35)");
  await page.emulateMedia({ forcedColors: "active" });
  await expect(copy).toHaveCSS("outline-style", "solid");
  await expect(copy).toHaveCSS("outline-width", "2px");
  await page.emulateMedia({ forcedColors: "none" });
  await page.locator("#prof-search").click();
  await expect(copy).toHaveCSS("box-shadow", "none");
  await expect(copy).toHaveCSS("outline-style", "none");
});

test("Copy waits for the clipboard and says when it fails", async ({ page }) => {
  await open(page, (fixture) => {
    fixture.holdMethods = ["copyText"];
  });
  await page.locator("#prof-pick").click();
  const copy = page.getByRole("button", { name: "Copy saved profile code for Email", exact: true });
  await copy.click();
  await expect(copy).toHaveAttribute("aria-busy", "true");
  await expect(copy).not.toHaveClass(/copy-confirmed/);
  await page.evaluate(() => window.__tuckReleaseHeld?.("copyText", { ok: false, error: "Clipboard is busy. Try again." }));
  await expect(copy).not.toHaveAttribute("aria-busy");
  await expect(copy).not.toHaveClass(/copy-confirmed/);
  await expect(page.locator(".toast.err")).toContainText("Clipboard is busy");
});

test("the keyboard reaches each profile and its own Copy button", async ({ page }) => {
  await open(page);
  await page.locator("#prof-pick").click();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: "Manage profiles", exact: true })).toBeFocused();
  await expect(page.locator(".profile-manage")).toHaveCSS("outline-style", "solid");
  await expect(page.locator(".profile-manage")).toHaveCSS("box-shadow", "none");
  await page.keyboard.press("Shift+Tab");
  await expect(page.locator("#prof-search")).toBeFocused();
  await expect(page.locator("#prof-search")).toHaveCSS("outline-style", "solid");
  await page.keyboard.press("ArrowDown");
  await expect(page.locator('.profile-option[data-profile-id="discord"] .profile-option-use')).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: "Copy saved profile code for Discord", exact: true })).toBeFocused();
  await page.keyboard.press("ArrowDown");
  const copy = page.locator('.profile-option[data-profile-id="email"] .profile-copy-code');
  await expect(copy).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(copy).toHaveClass(/copy-confirmed/);
  await expect(page.locator("#prof-sel")).toHaveValue("discord");
  await page.keyboard.press("Escape");
  await expect(page.locator("#prof-pick")).toBeFocused();
});

test("an empty profile list still offers Save as new on the card", async ({ page }) => {
  await open(
    page,
    (fixture) => {
      fixture.responses.getSettings = { ...(fixture.responses.getSettings as object), profiles: [] };
    },
    "No profile",
  );
  await expect(page.getByRole("button", { name: "Save as new profile", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Save to profile", exact: true })).toBeHidden();
  await page.getByRole("button", { name: "Save as new profile", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Save profile as" })).toBeVisible();
});

test("Copy draws a whole check and fades it back", async ({ page }) => {
  await open(page, (fixture) => {
    fixture.holdMethods = ["copyText"];
  });
  await page.locator("#prof-pick").click();
  const copy = page.locator('.profile-option[data-profile-id="email"] .profile-copy-code');
  await page.clock.install({ time: new Date("2026-11-27T12:00:00Z") });
  await page.clock.pauseAt(new Date("2026-11-27T12:00:00Z"));
  await copy.evaluate((button) => {
    if (button instanceof HTMLButtonElement) button.click();
  });
  await expect(copy).toHaveAttribute("aria-busy", "true");
  await expect(copy).not.toHaveClass(/copy-confirmed/);
  // sample the check part way through its stroke, the moment it starts
  await copy.evaluate((button) => {
    const observer = new MutationObserver(() => {
      if (!button.classList.contains("copy-confirmed")) return;
      observer.disconnect();
      const tick = button.querySelector<SVGSVGElement>(".copy-feedback-check")!;
      const path = tick.querySelector("path")!;
      const stroke = path.getAnimations().find((item) => item instanceof CSSTransition && item.transitionProperty === "stroke-dashoffset")!;
      stroke.pause();
      stroke.currentTime = 80;
      const sample = {
        opacity: getComputedStyle(tick).opacity,
        fade: getComputedStyle(button.querySelector(".copy-feedback-icon")!).transitionDuration,
        draw: Number(stroke.effect!.getTiming().duration),
        offset: Number.parseFloat(getComputedStyle(path).strokeDashoffset),
      };
      button.setAttribute("data-draw-sample", JSON.stringify(sample));
    });
    observer.observe(button, { attributes: true, attributeFilter: ["class"] });
  });
  await page.evaluate(() => window.__tuckReleaseHeld?.("copyText"));
  await expect(copy).toHaveAttribute("data-draw-sample");
  const sample = JSON.parse((await copy.getAttribute("data-draw-sample"))!) as { opacity: string; fade: string; draw: number; offset: number };
  expect(sample.opacity).toBe("1");
  expect(sample.fade).toBe("0.08s");
  expect(sample.draw).toBe(160);
  expect(sample.offset).toBeCloseTo(0.5, 2);
  const stroke = copy.locator(".copy-feedback-check path");
  const tick = copy.locator(".copy-feedback-check");
  await stroke.evaluate((path) => {
    for (const animation of path.getAnimations()) animation.finish();
  });
  await page.clock.runFor(1500);
  await expect(copy).not.toHaveClass(/copy-confirmed/);
  expect(await stroke.evaluate((path) => getComputedStyle(path).strokeDashoffset)).toBe("0px");
  expect(await stroke.evaluate((path) => getComputedStyle(path).transitionDuration)).toBe("0s");
  await tick.evaluate(
    (element) =>
      new Promise<void>((resolve) => {
        const fades = element.getAnimations().filter((item) => item instanceof CSSTransition && item.transitionProperty === "opacity");
        if (!fades.length) {
          resolve();
          return;
        }
        element.addEventListener("transitionend", () => resolve(), { once: true });
        for (const fade of fades) fade.finish();
      }),
  );
  await expect(copy).not.toHaveClass(/copy-drawn/);
  expect(await stroke.evaluate((path) => getComputedStyle(path).strokeDashoffset)).toBe("1px");
});

test("with Animations off, Copy still shows its check, with no press or drawing", async ({ page }) => {
  await open(page, (fixture) => {
    fixture.responses.getSettings = { ...(fixture.responses.getSettings as object), animations: false };
  });
  await page.locator("#prof-pick").click();
  const copy = page.locator('.profile-option[data-profile-id="email"] .profile-copy-code');
  await copy.hover();
  await page.mouse.down();
  await expect(copy).not.toHaveClass(/copy-pressed/);
  await expect(copy.locator(".copy-feedback-visual")).toHaveCSS("transform", "none");
  await page.mouse.up();
  await expect(copy).toHaveClass(/copy-confirmed/);
  await expect(copy.locator(".copy-feedback-check")).toHaveCSS("opacity", "1");
  await expect(copy.locator(".copy-feedback-check path")).toHaveCSS("transition-duration", "0s");
});

test("the menu fits at 960 wide with larger text", async ({ page }) => {
  await open(page);
  await page.setViewportSize({ width: 960, height: 720 });
  await page.getByRole("button", { name: "Inspector", exact: true }).click();
  await page.locator("#right").evaluate(async (element) => {
    await Promise.all(element.getAnimations().map((animation) => animation.finished.catch(() => undefined)));
  });
  await page.evaluate(() => document.documentElement.style.setProperty("--text-scale", "1.25"));
  await page.locator("#prof-pick").click();
  const fit = await page.evaluate(() => {
    const menu = document.getElementById("prof-menu")!;
    return { overflow: menu.scrollWidth > menu.clientWidth, bottom: menu.getBoundingClientRect().bottom };
  });
  expect(fit.overflow).toBe(false);
  expect(fit.bottom).toBeLessThanOrEqual(712);
  await expect(page.locator("#prof-search")).toBeVisible();
});
