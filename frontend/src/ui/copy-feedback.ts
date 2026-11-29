import { motionEnabled } from "./motion.ts";

export interface CopyFeedbackState {
  readonly pressed: boolean;
  readonly copied: boolean;
}

export interface CopyFeedbackClock {
  now: () => number;
  later: (run: () => void, delay: number) => number;
  cancel: (timer: number) => void;
}

// a quick click still shows the press for this long, so it doesn't flicker
const SHORTEST_PRESS_MS = 80;
const COPIED_MS = 1500;

export function createCopyFeedback(paint: (state: CopyFeedbackState) => void, clock: CopyFeedbackClock) {
  let pressed = false;
  let copied = false;
  let started: number | null = null;
  let pressTimer: number | undefined;
  let copiedTimer: number | undefined;
  let disposed = false;
  const emit = (): void => paint({ pressed, copied });
  const cancelPress = (): void => {
    if (pressTimer !== undefined) clock.cancel(pressTimer);
    pressTimer = undefined;
  };
  const clearCopied = (): void => {
    if (disposed) return;
    if (copiedTimer !== undefined) clock.cancel(copiedTimer);
    copiedTimer = undefined;
    copied = false;
    emit();
  };
  return {
    press(): void {
      if (disposed) return;
      cancelPress();
      started = clock.now();
      pressed = true;
      emit();
    },
    release(canceled = false): void {
      if (disposed || started === null) return;
      const remaining = canceled ? 0 : Math.max(0, SHORTEST_PRESS_MS - (clock.now() - started));
      started = null;
      const finish = (): void => {
        pressTimer = undefined;
        pressed = false;
        emit();
      };
      if (remaining) pressTimer = clock.later(finish, remaining);
      else finish();
    },
    clearCopied,
    succeed(): void {
      if (disposed) return;
      if (copiedTimer !== undefined) clock.cancel(copiedTimer);
      copied = true;
      emit();
      copiedTimer = clock.later(clearCopied, COPIED_MS);
    },
    dispose(): void {
      cancelPress();
      clearCopied();
      started = null;
      pressed = false;
      disposed = true;
      emit();
    },
  };
}

const SVG = "http://www.w3.org/2000/svg";

function icon(doc: Document, className: string, size: number, paths: readonly string[]): SVGSVGElement {
  const svg = doc.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", `0 0 ${size} ${size}`);
  svg.classList.add(className);
  for (const data of paths) {
    const path = doc.createElementNS(SVG, "path");
    path.setAttribute("d", data);
    // the check is drawn by its stroke, measured as 0 to 1
    if (className === "copy-feedback-check") path.setAttribute("pathLength", "1");
    svg.append(path);
  }
  return svg;
}

export function createCopyButton(doc: Document, label: string): HTMLButtonElement {
  const button = doc.createElement("button");
  button.type = "button";
  button.className = "profile-copy-code";
  button.dataset.copyFeedback = "";
  button.dataset.copyLabel = label;
  button.dataset.tip = label;
  button.setAttribute("aria-label", label);
  const visual = doc.createElement("span");
  visual.className = "copy-feedback-visual";
  visual.setAttribute("aria-hidden", "true");
  visual.append(
    icon(doc, "copy-feedback-icon", 16, [
      "M7 5.5h5A1.5 1.5 0 0 1 13.5 7v5a1.5 1.5 0 0 1-1.5 1.5H7A1.5 1.5 0 0 1 5.5 12V7A1.5 1.5 0 0 1 7 5.5Z",
      "M10.5 5.5V4A1.5 1.5 0 0 0 9 2.5H4A1.5 1.5 0 0 0 2.5 4v5A1.5 1.5 0 0 0 4 10.5h1.5",
    ]),
    icon(doc, "copy-feedback-check", 18, ["M3.5 9 7.2 12.5 14.5 5"]),
  );
  button.append(visual);
  return button;
}

export function installCopyFeedback(container: HTMLElement) {
  const doc = container.ownerDocument;
  const view = doc.defaultView;
  if (!view) throw new Error("Copy feedback needs a window.");
  const clock: CopyFeedbackClock = {
    now: () => view.performance.now(),
    later: (run, delay) => view.setTimeout(run, delay),
    cancel: (timer) => view.clearTimeout(timer),
  };
  const controls = new Map<HTMLButtonElement, ReturnType<typeof createCopyFeedback>>();
  let held: { pointerId: number; control: ReturnType<typeof createCopyFeedback> } | null = null;

  function control(button: HTMLButtonElement) {
    let found = controls.get(button);
    if (found) return found;
    const tick = button.querySelector<SVGSVGElement>(".copy-feedback-check")!;
    const stroke = tick.querySelector("path")!;
    let wasCopied = false;
    found = createCopyFeedback((state) => {
      button.classList.toggle("copy-pressed", state.pressed);
      if (state.copied && !wasCopied) {
        button.classList.remove("copy-drawn");
        // a repeated copy starts its stroke from the beginning, even during the return fade
        void getComputedStyle(stroke).strokeDashoffset;
        button.classList.add("copy-drawn");
      }
      button.classList.toggle("copy-confirmed", state.copied);
      const label = button.dataset.copyLabel ?? "Copy settings code";
      button.setAttribute("aria-label", state.copied ? `Copied · ${label}` : label);
      button.dataset.tip = state.copied ? "Copied" : label;
      if (!state.copied && getComputedStyle(tick).transitionDuration === "0s") button.classList.remove("copy-drawn");
      wasCopied = state.copied;
    }, clock);
    controls.set(button, found);
    return found;
  }

  const onDown = (event: PointerEvent): void => {
    const button = event.target instanceof Element ? event.target.closest<HTMLButtonElement>("[data-copy-feedback]") : null;
    if (!button || event.button !== 0 || button.disabled || button.hasAttribute("aria-busy") || !motionEnabled(doc)) return;
    held?.control.release(true);
    const next = control(button);
    next.press();
    held = { pointerId: event.pointerId, control: next };
  };
  const onRelease = (event: PointerEvent): void => {
    if (!held || held.pointerId !== event.pointerId) return;
    held.control.release(event.type === "pointercancel");
    held = null;
  };
  const onBlur = (): void => {
    held?.control.release(true);
    held = null;
  };
  const onTransition = (event: TransitionEvent): void => {
    const target = event.target;
    if (!(target instanceof Element) || !target.classList.contains("copy-feedback-check") || event.propertyName !== "opacity") return;
    const button = target.closest<HTMLButtonElement>("[data-copy-feedback]");
    if (button && !button.classList.contains("copy-confirmed")) button.classList.remove("copy-drawn");
  };
  container.addEventListener("pointerdown", onDown);
  container.addEventListener("transitionend", onTransition);
  view.addEventListener("pointerup", onRelease, true);
  view.addEventListener("pointercancel", onRelease, true);
  view.addEventListener("blur", onBlur);

  const reset = (): void => {
    held = null;
    for (const item of controls.values()) item.dispose();
    controls.clear();
  };
  return {
    start(button: HTMLButtonElement): void {
      control(button).clearCopied();
      button.classList.remove("copy-drawn");
      button.setAttribute("aria-busy", "true");
    },
    succeed(button: HTMLButtonElement): void {
      if (container.contains(button)) control(button).succeed();
    },
    finish(button: HTMLButtonElement): void {
      button.removeAttribute("aria-busy");
    },
    reset,
    dispose(): void {
      reset();
      container.removeEventListener("pointerdown", onDown);
      container.removeEventListener("transitionend", onTransition);
      view.removeEventListener("pointerup", onRelease, true);
      view.removeEventListener("pointercancel", onRelease, true);
      view.removeEventListener("blur", onBlur);
    },
  };
}
