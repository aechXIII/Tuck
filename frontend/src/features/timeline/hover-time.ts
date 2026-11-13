// the time under the pointer: while it moves over the timeline, a thin line and its time on the
// ruler, the same two parts the right-click menu draws, so you see where a split or a marker would
// land before you click

export interface HoverTimeHost {
  readonly document: Document;
  /** the video's length; 0 while there is nothing to point at */
  duration: () => number;
  /** the time at a pointer position, read the way a click on the timeline reads it */
  timeAt: (clientX: number) => number;
  formatTime: (seconds: number) => string;
  /** a drag on the timeline shows its own feedback */
  dragging: () => boolean;
}

export function installHoverTime(host: HoverTimeHost): void {
  const doc = host.document;
  const frame = doc.getElementById("sequence-frame");
  const layer = doc.getElementById("seq-hover");
  const found = {
    line: layer?.querySelector<HTMLElement>(".edit-preview-here"),
    chip: layer?.querySelector<HTMLElement>(".edit-preview-time"),
  };
  if (!frame || !layer || !found.line || !found.chip) return;
  const hover = layer;
  const line = found.line;
  const chip = found.chip;

  let pointer: { x: number; target: EventTarget | null } | null = null;
  let shownLeft = "";
  let shownText = "";

  function hide(): void {
    if (hover.classList.contains("on")) hover.classList.remove("on");
  }

  // a menu draws its own line, and the names cover the lanes they sit over
  function inTheWay(target: EventTarget | null): boolean {
    if (doc.querySelector(".row-menu:not([hidden])")) return true;
    return target instanceof Element && !!target.closest(".seq-head, #tl-corner-time");
  }

  // the line reaches across every lane and the time sits on the ruler, as the menu's do
  function place(): boolean {
    const lanes = Array.from(doc.querySelectorAll("#sequence-stack .seq-lane"))
      .map((lane) => lane.getBoundingClientRect())
      .filter((box) => box.height > 0);
    const ruler = doc.getElementById("sequence-ruler")?.getBoundingClientRect();
    if (!lanes.length || !ruler) return false;
    const top = hover.getBoundingClientRect().top;
    const first = Math.min(...lanes.map((box) => box.top));
    const last = Math.max(...lanes.map((box) => box.bottom));
    line.style.top = first - top + "px";
    line.style.height = last - first + "px";
    chip.style.top = ruler.top - top + 1 + "px";
    return true;
  }

  function show(clientX: number, target: EventTarget | null): void {
    const duration = host.duration();
    if (!(duration > 0) || host.dragging() || inTheWay(target)) return hide();
    const box = hover.getBoundingClientRect();
    if (clientX < box.left || clientX > box.right) return hide();
    if (!hover.classList.contains("on") && !place()) return;
    const time = host.timeAt(clientX);
    // only what changed is written, since this runs with every move of the pointer
    const left = Math.round((time / duration) * 1e6) / 1e4 + "%";
    if (left !== shownLeft) {
      shownLeft = left;
      line.style.left = left;
      chip.style.left = left;
    }
    const text = host.formatTime(time);
    if (text !== shownText) {
      shownText = text;
      chip.textContent = text;
    }
    hover.classList.add("on");
  }

  frame.addEventListener("pointermove", (event) => {
    // a touch has no hover, and a pressed button means something is being dragged or chosen
    if (event.pointerType === "touch" || event.buttons !== 0) {
      pointer = null;
      return hide();
    }
    pointer = { x: event.clientX, target: event.target };
    show(event.clientX, event.target);
  }, { passive: true });
  frame.addEventListener("pointerleave", () => {
    pointer = null;
    hide();
  });
  frame.addEventListener("pointerdown", hide);
  // scrolling a zoomed timeline brings another time under a pointer that stays still
  frame.addEventListener("scroll", () => {
    if (pointer && hover.classList.contains("on")) show(pointer.x, pointer.target);
  }, { passive: true });
}
