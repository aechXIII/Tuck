// Tuck's switches are a slider with two stops (.toggle-track in styles.css). This adds what a slider does
// that CSS can't: the thumb can be dragged, following the pointer from where it was grabbed and landing on
// the nearer stop, and a change made from the keyboard lands without sliding, as keyboard commands never
// animate. The native checkbox or switch button keeps owning the state; a drag only ever clicks it.

const OWNER = "label.toggle-row, button[role='switch']";
// a press that moves less than this is a click
const DRAG_START = 3;
// a press this close to the switch still grabs it, so the small thumb is easy to catch
const GRAB_SLACK = { x: 4, y: 8 };

type Control = HTMLInputElement | HTMLButtonElement;

interface Drag {
  readonly owner: HTMLElement;
  readonly control: Control;
  readonly track: HTMLElement;
  readonly pointerId: number;
  readonly startX: number;
  readonly scale: number;
  readonly from: number;
  readonly travel: number;
  x: number;
  moved: boolean;
}

function ownerOf(target: EventTarget | null): HTMLElement | null {
  return target instanceof Element ? target.closest<HTMLElement>(OWNER) : null;
}

function controlOf(owner: HTMLElement): Control | null {
  if (owner instanceof HTMLButtonElement) return owner;
  return owner.querySelector<HTMLInputElement>(":scope > input[type='checkbox']");
}

function isOn(control: Control): boolean {
  return control instanceof HTMLInputElement ? control.checked : control.getAttribute("aria-checked") === "true";
}

export function installSwitches(documentRef: Document): void {
  const root = documentRef.documentElement;
  const view = documentRef.defaultView;
  if (!view) return;
  let drag: Drag | null = null;
  let swallow: HTMLElement | null = null;

  // the styles drop the switches' motion while this is set; any later press clears it
  view.addEventListener("keydown", () => {
    if (!("keys" in root.dataset)) root.dataset.keys = "";
  }, true);
  view.addEventListener("pointerdown", (event) => {
    delete root.dataset.keys;
    if (event.button !== 0) return;
    const owner = ownerOf(event.target);
    const control = owner && controlOf(owner);
    const track = owner?.querySelector<HTMLElement>(":scope > .toggle-track");
    if (!owner || !control || !track || control.disabled) return;
    // only the switch itself drags; a press on the row's words stays a plain click
    const box = track.getBoundingClientRect();
    const near = event.clientX >= box.left - GRAB_SLACK.x && event.clientX <= box.right + GRAB_SLACK.x
      && event.clientY >= box.top - GRAB_SLACK.y && event.clientY <= box.bottom + GRAB_SLACK.y;
    if (!near || !track.offsetWidth) return;
    const travel = track.offsetWidth - track.offsetHeight;
    drag = {
      owner, control, track, pointerId: event.pointerId, startX: event.clientX,
      scale: box.width / track.offsetWidth || 1,
      from: isOn(control) ? travel : 0, travel, x: 0, moved: false,
    };
  }, true);

  view.addEventListener("pointermove", (event) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const moved = event.clientX - drag.startX;
    if (!drag.moved && Math.abs(moved) < DRAG_START) return;
    const x = Math.round(Math.max(0, Math.min(drag.travel, drag.from + moved / drag.scale)));
    if (drag.moved && x === drag.x) return;
    drag.x = x;
    if (!drag.moved) {
      drag.moved = true;
      drag.track.classList.add("dragging");
    }
    // the track has no children, so setting its own property restyles nothing else
    drag.track.style.setProperty("--switch-drag", `${x}px`);
  }, true);

  const release = (event: PointerEvent, landed: boolean) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const { owner, control, track, moved, x, travel } = drag;
    drag = null;
    if (!moved) return;
    swallow = owner;
    // the click that ends a drag arrives right after this and is answered by the drag, so the landing
    // waits until it has been swallowed
    view.setTimeout(() => {
      swallow = null;
      track.classList.remove("dragging");
      track.style.removeProperty("--switch-drag");
      if (landed && !control.disabled && isOn(control) !== x > travel / 2) control.click();
    }, 0);
  };
  view.addEventListener("pointerup", (event) => release(event, true), true);
  view.addEventListener("pointercancel", (event) => release(event, false), true);

  view.addEventListener("click", (event) => {
    if (!swallow || ownerOf(event.target) !== swallow) return;
    event.preventDefault();
    event.stopImmediatePropagation();
  }, true);
}
