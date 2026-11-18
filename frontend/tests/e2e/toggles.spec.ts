import { expect, test } from "@playwright/test";
import { healthyBackendFixture, installFakeBackend, withVideo } from "../fixtures/fake-backend";

for (const width of [1240, 960]) {
  test(`switches retain keyboard behavior and alignment at ${width}`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: width === 960 ? 640 : 800 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await installFakeBackend(page, withVideo(healthyBackendFixture()));
    await page.goto("/");
    if (width === 960) await page.getByRole("button", { name: "Inspector", exact: true }).click();
    await page.locator("#frame-blending-panel > summary").click();
    await page.locator("#frame-blending-panel").getByText("Advanced settings", { exact: true }).click();
    const blend = page.getByRole("switch", { name: "Enable frame blending", exact: true });
    const linear = page.getByRole("switch", { name: "Blend in linear light", exact: true });
    await expect(linear).toBeDisabled();
    // focus rings only show after Tab, so reach the switch the way a keyboard user would
    await page.locator("#frame-blending-panel > summary").focus();
    await page.keyboard.press("Tab");
    await expect(blend).toBeFocused();
    await page.keyboard.press("Space");
    await expect(blend).toBeChecked();
    await expect(linear).toBeEnabled();
    await expect(page.locator("#blend-enabled + .toggle-track")).toHaveCSS("outline-style", "solid");
    const thumbMotion = (id: string) => page.locator(`#${id} + .toggle-track`).evaluate((track) =>
      getComputedStyle(track, "::after").transitionDuration);
    // a change from the keyboard lands at once; one from a click slides
    expect(await thumbMotion("blend-enabled")).toBe("0s");
    await page.getByText("Blend in linear light", { exact: true }).click();
    await expect(linear).toBeChecked();
    expect(await thumbMotion("blend-linear")).toBe("0.12s, 0.12s, 0.12s, 0.08s");
    await page.screenshot({ path: testInfo.outputPath(`effects-${width}.png`) });
    await page.locator("#lut-panel > summary").click();
    await expect(page.locator("#lut-adjustments")).toBeHidden();
    await page.getByRole("button", { name: "Settings", exact: true }).click();
    await page.screenshot({ path: testInfo.outputPath(`settings-${width}.png`) });
    await page.getByRole("button", { name: "Profiles", exact: true }).click();
    await page.getByRole("button", { name: "New profile", exact: true }).click();
    for (const name of ["Use source resolution", "Use source frame rate", "Apply transform settings from this profile", "Copy when possible"]) {
      const control = page.getByRole("switch", { name, exact: true });
      await control.scrollIntoViewIfNeeded();
      await control.focus();
      const checked = await control.isChecked();
      await page.keyboard.press("Space");
      await expect(control).toBeChecked({ checked: !checked });
      const bounds = await control.locator("..").evaluate((label) => {
        const track = label.querySelector(".toggle-track")!.getBoundingClientRect();
        const text = label.querySelector("span")!.getBoundingClientRect();
        return { right: track.right, edge: label.getBoundingClientRect().right, gap: track.left - text.right };
      });
      // the switch sits at the row's inner edge, where every other control ends
      expect(bounds.edge - bounds.right).toBeCloseTo(16, 0);
      expect(bounds.gap).toBeGreaterThanOrEqual(11);
    }
    await page.screenshot({ path: testInfo.outputPath(`profile-${width}.png`) });
  });
}

test("a switch can be dragged to either stop, and a short drag lands back where it started", async ({ page }) => {
  await page.setViewportSize({ width: 1240, height: 800 });
  await installFakeBackend(page, withVideo(healthyBackendFixture()));
  await page.goto("/");
  await page.locator("#frame-blending-panel > summary").click();
  const blend = page.getByRole("switch", { name: "Enable frame blending", exact: true });
  // inside the closed Advanced settings, so found by id
  const linear = page.locator("#blend-linear");
  const track = page.locator("#blend-enabled + .toggle-track");
  const thumbAt = () => track.evaluate((element) => new DOMMatrix(getComputedStyle(element, "::after").transform).m41);
  const drag = async (from: number, to: number) => {
    const box = (await track.boundingBox())!;
    const y = box.y + box.height / 2;
    await page.mouse.move(box.x + from, y);
    await page.mouse.down();
    await page.mouse.move(box.x + to, y, { steps: 6 });
    // the thumb follows the pointer from where it was grabbed, whichever stop it started on
    const start = from > 15 ? 18 : 0;
    expect(await thumbAt()).toBeCloseTo(Math.max(0, Math.min(18, start + to - from)), 0);
    await page.mouse.up();
  };
  await drag(6, 28);
  await expect(blend).toBeChecked();
  // the drag went through the switch's own change, so what depends on it follows
  await expect(linear).toBeEnabled();
  await drag(24, 18);
  await expect(blend).toBeChecked();
  await drag(24, 2);
  await expect(blend).not.toBeChecked();
  await expect(linear).toBeDisabled();
  await expect(track).not.toHaveClass(/dragging/);
  // pressing without moving is an ordinary click
  const box = (await track.boundingBox())!;
  await page.mouse.click(box.x + 6, box.y + box.height / 2);
  await expect(blend).toBeChecked();
});

test("the audio switches drag and click like the others", async ({ page }) => {
  await page.setViewportSize({ width: 1240, height: 800 });
  await installFakeBackend(page, withVideo(healthyBackendFixture()));
  await page.goto("/");
  await page.locator("#insp-tab-edit").click();
  const output = page.getByRole("switch", { name: "Include audio in export", exact: true });
  await expect(output).toHaveAttribute("aria-checked", "true");
  const box = (await output.locator(".toggle-track").boundingBox())!;
  const y = box.y + box.height / 2;
  await page.mouse.move(box.x + 24, y);
  await page.mouse.down();
  await page.mouse.move(box.x + 2, y, { steps: 6 });
  await page.mouse.up();
  await expect(output).toHaveAttribute("aria-checked", "false");
  await output.click();
  await expect(output).toHaveAttribute("aria-checked", "true");
});

test("Snap and Keyframes are words that stay pressed and keep their width", async ({ page }) => {
  await page.setViewportSize({ width: 1240, height: 800 });
  await installFakeBackend(page, withVideo(healthyBackendFixture()));
  await page.goto("/");
  const snap = page.getByRole("button", { name: "Toggle timeline snapping", exact: true });
  await expect(snap).toBeEnabled();
  await expect(snap).toHaveAttribute("aria-pressed", "true");
  const look = () => snap.evaluate((button) => {
    const style = getComputedStyle(button);
    return { width: button.getBoundingClientRect().width, weight: style.fontWeight, fill: style.backgroundColor, border: style.borderStyle };
  });
  await page.mouse.move(0, 0);
  const on = await look();
  await snap.click();
  await expect(snap).toHaveAttribute("aria-pressed", "false");
  await page.mouse.move(0, 0);
  const off = await look();
  expect(off.width).toBe(on.width);
  expect([on.weight, off.weight]).toEqual(["700", "500"]);
  expect(off.fill).toBe("rgba(0, 0, 0, 0)");
  expect(on.fill).not.toBe(off.fill);
  // a pressed key is a surface and a bold label, never an outline
  expect([on.border, off.border]).toEqual(["none", "none"]);
  await expect(page.locator(".timeline-switch")).toHaveCount(0);
});
