import type { TimeFormat } from "../../backend/types.ts";
import { formatClockTime, parseClockTime } from "../editor/time-format.ts";

// the playhead time takes a click: it turns into a field, Enter goes to the time typed there, and
// Escape or clicking away leaves the playhead where it was

export interface GoToTimeHost {
  readonly document: Document;
  /** the video's length; 0 while there is nowhere to go */
  duration: () => number;
  format: () => TimeFormat;
  fps: () => number | undefined;
  seek: (seconds: number) => void;
}

export function installGoToTime(host: GoToTimeHost): void {
  const doc = host.document;
  const corner = doc.getElementById("tl-corner-time");
  const button = doc.getElementById("tl-time-go");
  if (!corner || !(button instanceof HTMLButtonElement)) return;
  const place = corner;
  const go = button;
  let field: HTMLInputElement | null = null;

  function close(focusBack: boolean): void {
    const open = field;
    field = null;
    open?.remove();
    go.hidden = false;
    if (focusBack) go.focus();
  }

  function goThere(input: HTMLInputElement): void {
    const duration = host.duration();
    const time = parseClockTime(input.value, host.format(), host.fps());
    if (time === null || time > duration) {
      input.setAttribute("aria-invalid", "true");
      input.title = `A time from ${formatClockTime(0, host.format(), host.fps())} to ${formatClockTime(duration, host.format(), host.fps())}`;
      return;
    }
    host.seek(time);
    close(true);
  }

  function open(): void {
    if (field || !(host.duration() > 0)) return;
    const input = doc.createElement("input");
    input.type = "text";
    input.id = "tl-time-field";
    input.className = "tl-time-field";
    input.value = go.textContent?.trim() ?? "";
    input.size = Math.max(9, input.value.length + 1);
    input.spellcheck = false;
    input.autocomplete = "off";
    input.setAttribute("aria-label", "Go to a time");
    input.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== "Escape") return;
      // the field answers these keys itself, so the editor's shortcuts leave them alone
      event.preventDefault();
      event.stopPropagation();
      if (event.key === "Escape") close(true);
      else goThere(input);
    });
    input.addEventListener("input", () => {
      input.removeAttribute("aria-invalid");
      input.removeAttribute("title");
    });
    input.addEventListener("blur", () => {
      if (field === input) close(false);
    });
    go.hidden = true;
    place.append(input);
    field = input;
    input.focus();
    input.select();
  }

  go.addEventListener("click", open);
}
