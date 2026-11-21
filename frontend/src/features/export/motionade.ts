import { updateWeightPreview, weightPreview } from "./frame-blending.ts";

// Motionade's settings as the backend reads them (tuck/models/motionade.py). Python checks them;
// the page only keeps what the panels show and sends it with the export.
export interface MotionadeSettings {
  deduplication: { enabled: boolean; mode: "auto" | "custom"; threshold: number; range: number };
  interpolation: {
    enabled: boolean;
    fps: number;
    /** set, Interpolated fps is this many times the recording's rate and `fps` is not used */
    multiple?: number;
    speed: string;
    tuning: string;
    gpu: boolean;
    half_size: boolean;
    gpu_search?: boolean;
    block_size?: number;
    algorithm?: number;
    mask_area?: number;
    scene_blend?: boolean;
    manual?: { super: string; vectors: string; smooth: string };
  };
  masking: { enabled: boolean; separate_hud: boolean; hud_limit: number; areas: unknown[]; mask_image: string; soft_edge: number };
  pre_blend: { enabled: boolean; fps: number; frames: number; weighting: string };
  blend: { enabled: boolean; rate?: { num: number; den: number }; amount: number; weighting: string; gamma: number; custom_weights: number[] };
  sharpening: { enabled: boolean; strength: number; when: string };
  hold_repair: { enabled: boolean; max_gap_ms: number };
}

// what Speed and Tuning set for the rows left to them, from the backend's plan preview
export interface MotionadePreview {
  set_by?: Record<string, { value: number | boolean; by: string }>;
  strings?: { super: string; vectors: string; smooth: string };
}

type Stage = "dedup" | "interp" | "preblend" | "blend" | "sharpen";
const STAGES: readonly Stage[] = ["dedup", "interp", "preblend", "blend", "sharpen"];
const TITLES: Readonly<Record<Stage, string>> = {
  dedup: "Deduplication",
  interp: "Interpolation",
  preblend: "Pre-blend",
  blend: "Frame blending",
  sharpen: "Sharpening",
};

// what each name's help says; the note is a quieter last line
const HELP: Readonly<Record<string, readonly [string, string, string?]>> = {
  "dedup-mode": ["Mode", "Finds frames the recording repeats, like when the game stutters, and makes new ones in their place. Auto uses blur's threshold. Custom lets you set your own.", "Up to 3 repeats in a row are replaced."],
  "dedup-threshold": ["Threshold", "How different two frames can be and still count as a repeat. Higher catches more repeats, but can mistake slow movement for one.", "blur uses 0.001."],
  method: ["Method", "What makes the in-between frames. SVP follows how blocks of the picture move from one frame to the next."],
  fps: ["Interpolated fps", "How many frames per second are made before blending. Type a rate like 1200, or a multiple like 20x to follow each recording's frame rate. More frames give smoother blur but take longer."],
  speed: ["Speed", "How carefully SVP looks for motion. Medium is the most careful and the slowest. Fastest is the quickest and the least exact."],
  tuning: ["Tuning", "Presets for different kinds of footage. Rows that read “Set by Tuning” follow it until you change them."],
  gpu: ["Use the graphics card", "Runs SVP on the graphics card, which is faster. Turn it off if your card has trouble with it."],
  block: ["Block size", "The size of the picture blocks SVP follows, in pixels. Smaller blocks catch finer motion but take longer and can be fooled by noise."],
  half: ["Half-size analysis", "Looks for motion on a half-size copy of the video. Faster, but a little less exact."],
  "gpu-search": ["GPU search", "Lets the motion search take shortcuts on the graphics card. It's faster at Medium speed and looks the same.", "Not used on Linux yet."],
  algorithm: ["Algorithm", "How SVP builds each new frame from the real frames around it. 13 Standard moves both into place and blends them, and keeps the real picture where they disagree. 23 Complicated also looks at the frames before and after, for cleaner edges."],
  mask: ["Mask area", "Where SVP can't tell how something moved, like where one object passes in front of another, it shows a blend of the real frames instead of a guess. Mask area sets how much it does that.", "0 turns it off. Higher looks softer but warps less."],
  scene: ["Blend at scene changes", "When a frame changes too much to follow, like at a cut or a very fast turn, SVP blends the two real frames instead of guessing. Off can show the change as a short hold."],
  manual: ["Use manual SVP strings", "Uses the Super, Vectors and Smooth settings below instead of the rows above. They start from what the rows above make."],
  super: ["Super", "SVP's settings for preparing the picture for the motion search."],
  vectors: ["Vectors", "SVP's settings for the motion search itself."],
  smooth: ["Smooth", "SVP's settings for making the new frames. Tuck sets the frame rate from Interpolated fps."],
  "pre-fps": ["Blend to (fps)", "Pre-blend first mixes the made frames down to this rate, then Frame blending finishes the job."],
  "pre-frames": ["Frames per blend", "How many made frames go into each pre-blended frame. More frames give a softer blur.", "An odd number up to 31."],
  "pre-curve": ["Weighting", "How much each frame counts in a pre-blend: all the same, more toward the middle, or more toward one end."],
  "blend-rate": ["Output frame rate", "The frame rate of the file you export."],
  "blend-amount": ["Blur amount", "How long each frame's blur lasts, as a share of the time between frames. 1 blends everything in between, 0.5 half of it."],
  "blend-curve": ["Weighting", "How much each frame counts in the blur: all the same, more toward the middle, or more toward one end."],
  weights: ["Custom weights", "Your own weights, earlier to later, in place of Weighting.", "Up to 64 numbers."],
  strength: ["Strength", "How much Sharpening sharpens the frames before they're blended. 0 does nothing."],
};

export function defaultMotionade(): MotionadeSettings {
  return {
    deduplication: { enabled: true, mode: "auto", threshold: 0.001, range: 2 },
    interpolation: { enabled: true, fps: 1200, speed: "medium", tuning: "weak", gpu: true, half_size: false },
    masking: { enabled: false, separate_hud: false, hud_limit: 6, areas: [], mask_image: "", soft_edge: 8 },
    pre_blend: { enabled: false, fps: 900, frames: 9, weighting: "gaussian" },
    blend: { enabled: true, amount: 1, weighting: "equal", gamma: 1, custom_weights: [] },
    sharpening: { enabled: false, strength: 0.35, when: "before_blending" },
    hold_repair: { enabled: false, max_gap_ms: 1000 / 30 },
  };
}

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** A profile's or a saved session's Motionade settings over the defaults; Python checks them again. */
export function motionadeFrom(raw: unknown): MotionadeSettings {
  const base = defaultMotionade();
  if (!record(raw)) return base;
  const merged = structuredClone(base) as unknown as Record<string, Record<string, unknown>>;
  for (const [stage, values] of Object.entries(raw)) {
    if (record(values) && record(merged[stage])) merged[stage] = { ...merged[stage], ...values };
  }
  return merged as unknown as MotionadeSettings;
}

/** The file's frame rate: Frame blending's, or the recording's. */
export function outputFps(settings: MotionadeSettings, recorded: number): number {
  const rate = settings.blend.rate;
  return rate ? rate.num / rate.den : recorded;
}

const UNREAD_RATE = "Type a frame rate, like 1200, or a multiple of the recording, like 20x.";

/** What Interpolated fps reads: a rate ("1200", "1200 fps") or a multiple of the recording ("20x"). */
export function parseInterpolatedRate(text: string): { fps: number } | { multiple: number } | null {
  const value = text.trim().toLowerCase().replace(",", ".");
  const times = /^(\d+(?:\.\d+)?)\s*[x\u00d7]$/.exec(value);
  if (times) return { multiple: Number(times[1]) };
  const rate = /^(\d+(?:\.\d+)?)(?:\s*fps)?$/.exec(value);
  return rate ? { fps: Number(rate[1]) } : null;
}

/** The rate Interpolation makes frames at, or 0 when it is a multiple of a rate not read yet. */
export function madeFps(interpolation: MotionadeSettings["interpolation"], recorded: number): number {
  if (interpolation.multiple === undefined) return interpolation.fps;
  return recorded > 0 ? interpolation.multiple * recorded : 0;
}

function multipleText(value: number): string {
  return `${Number(value.toFixed(2))}x`;
}

function fpsText(value: number): string {
  return `${Number(value.toFixed(2))} fps`;
}

function parseWeights(text: string): number[] {
  return text.split(/[\s,]+/).filter(Boolean).map(Number);
}

export interface MotionadeHost {
  readonly document: Document;
  /** a setting changed, so the export request and its plan change too */
  readonly changed: () => void;
  /** the selected video's frame rate, or 0 before it is read */
  readonly recordedFps: () => number;
}

export interface MotionadeControls {
  apply(settings: MotionadeSettings | null): void;
  read(): MotionadeSettings;
  setActive(active: boolean): void;
  setPreview(preview: MotionadePreview | null): void;
  setBackendError(message: string): void;
  paintRates(): void;
}

export function installMotionade(host: MotionadeHost): MotionadeControls {
  const doc = host.document;
  const byId = <T extends HTMLElement = HTMLElement>(id: string): T => doc.getElementById(id) as T;
  const input = (id: string): HTMLInputElement => byId<HTMLInputElement>(id);
  const select = (id: string): HTMLSelectElement => byId<HTMLSelectElement>(id);
  let state = defaultMotionade();
  let preview: MotionadePreview | null = null;
  let active = false;
  // Motionade's error shows under the row last changed, and never while that row is typed in
  const error = byId("m-error");
  const errorHome = error.nextElementSibling;
  let lastLine: HTMLElement | null = null;
  let typing = false;
  let heldError = "";

  const stageOn: Record<Stage, () => boolean> = {
    dedup: () => state.deduplication.enabled,
    interp: () => state.interpolation.enabled,
    preblend: () => state.pre_blend.enabled,
    blend: () => state.blend.enabled,
    sharpen: () => state.sharpening.enabled,
  };
  function setStage(stage: Stage, on: boolean): void {
    if (stage === "dedup") state.deduplication.enabled = on;
    else if (stage === "interp") state.interpolation.enabled = on;
    else if (stage === "preblend") state.pre_blend.enabled = on;
    else if (stage === "blend") state.blend.enabled = on;
    else state.sharpening.enabled = on;
  }

  function summary(stage: Stage): string {
    if (stage === "dedup") return state.deduplication.mode === "custom" ? "Custom" : "Auto";
    if (stage === "interp") {
      const i = state.interpolation;
      const made = madeFps(i, host.recordedFps());
      if (i.multiple === undefined) return `SVP · ${i.fps} fps`;
      return made > 0 ? `SVP · ${multipleText(i.multiple)} · ${fpsText(made)}` : `SVP · ${multipleText(i.multiple)}`;
    }
    if (stage === "preblend") return `${state.pre_blend.fps} fps · ${state.pre_blend.frames} per blend`;
    if (stage === "blend") return `${state.blend.amount}× blur`;
    return `${state.sharpening.strength} · before blending`;
  }

  function setBy(key: string, fallback: string): string {
    const entry = preview?.set_by?.[key];
    if (!entry) return `Set by ${fallback}`;
    const value = typeof entry.value === "boolean" ? (entry.value ? "on" : "off") : String(entry.value);
    return `Set by ${entry.by} · ${value}`;
  }

  function paint(): void {
    for (const stage of STAGES) {
      const on = stageOn[stage]();
      const panel = byId<HTMLDetailsElement>(`m-${stage}-panel`);
      panel.classList.toggle("m-off", !on);
      byId(`m-${stage}-sum`).textContent = on ? summary(stage) : "";
      const act = byId<HTMLButtonElement>(`m-${stage}-act`);
      act.textContent = on ? "Turn off" : "Turn on";
      act.dataset.on = String(on);
      act.setAttribute("aria-label", `${on ? "Turn off" : "Turn on"} ${TITLES[stage].toLowerCase()}`);
    }
    const d = state.deduplication;
    for (const cell of doc.querySelectorAll<HTMLButtonElement>("[data-dedup-mode]")) {
      const chosen = cell.dataset.dedupMode === d.mode;
      cell.setAttribute("aria-checked", String(chosen));
      cell.classList.toggle("on", chosen);
    }
    input("m-dedup-threshold").closest<HTMLElement>(".export-setting-line")!.hidden = d.mode !== "custom";
    keepValue(input("m-dedup-threshold"), d.threshold);
    const i = state.interpolation;
    const fps = input("m-fps");
    if (doc.activeElement !== fps) fps.value = i.multiple === undefined ? String(i.fps) : multipleText(i.multiple);
    paintEquals();
    select("m-speed").value = i.speed;
    select("m-tuning").value = i.tuning;
    input("m-gpu").checked = i.gpu;
    input("m-half").checked = i.half_size;
    const autoSearch = preview?.set_by?.["gpu_search"]?.value;
    const search = input("m-gpu-search");
    search.disabled = !i.gpu;
    search.checked = i.gpu && (i.gpu_search ?? (typeof autoSearch === "boolean" ? autoSearch : i.speed === "medium" && i.tuning !== "animation"));
    const block = select("m-block");
    block.options[0]!.textContent = setBy("block_size", i.tuning === "animation" ? "Tuning" : "Speed");
    block.value = i.block_size === undefined ? "" : String(i.block_size);
    const algorithm = select("m-algorithm");
    algorithm.options[0]!.textContent = setBy("algorithm", "Tuning");
    algorithm.value = i.algorithm === undefined ? "" : String(i.algorithm);
    const mask = input("m-mask-area");
    mask.placeholder = setBy("mask_area", "Tuning");
    if (doc.activeElement !== mask) mask.value = i.mask_area === undefined ? "" : String(i.mask_area);
    const autoScene = preview?.set_by?.["scene_blend"]?.value;
    input("m-scene").checked = i.scene_blend ?? (typeof autoScene === "boolean" ? autoScene : i.tuning === "weak");
    const manual = i.manual !== undefined;
    input("m-manual").checked = manual;
    byId<HTMLFieldSetElement>("m-interp-rows").disabled = manual;
    byId<HTMLFieldSetElement>("m-strings").disabled = !manual;
    for (const key of ["super", "vectors", "smooth"] as const) {
      const field = input(`m-${key}`);
      if (doc.activeElement !== field) field.value = i.manual?.[key] ?? preview?.strings?.[key] ?? "";
    }
    const p = state.pre_blend;
    keepValue(input("m-pre-fps"), p.fps);
    keepValue(input("m-pre-frames"), p.frames);
    select("m-pre-weighting").value = p.weighting;
    const b = state.blend;
    select("m-blend-rate").value = b.rate ? String(b.rate.num / b.rate.den) : "";
    keepValue(input("m-blend-amount"), b.amount);
    select("m-blend-weighting").value = b.weighting;
    const weights = input("m-blend-weights");
    if (doc.activeElement !== weights) weights.value = b.custom_weights.join(", ");
    const made = state.pre_blend.enabled ? state.pre_blend.fps : i.enabled ? madeFps(i, host.recordedFps()) : host.recordedFps();
    const out = outputFps(state, host.recordedFps());
    updateWeightPreview(
      byId("m-blend-chart") as unknown as Parameters<typeof updateWeightPreview>[0],
      weightPreview(
        { enabled: b.enabled, amount: b.amount, curve: b.weighting, sigma: 0.25, peak: 0.5, power: 1, custom_weights: b.custom_weights, linear_light: false },
        made,
        out,
      ),
    );
    keepValue(input("m-sharpen-strength"), state.sharpening.strength);
    paintRates();
  }

  // a field being typed in keeps what is typed until it is left
  function keepValue(field: HTMLInputElement, value: number): void {
    if (doc.activeElement !== field) field.value = String(value);
  }

  function paintRates(): void {
    const recorded = host.recordedFps();
    const i = state.interpolation;
    byId("m-rate-recorded").textContent = recorded > 0 ? fpsText(recorded) : "";
    const made = byId("m-rate-made");
    const rate = madeFps(i, recorded);
    made.textContent = !i.enabled ? "Off" : rate > 0 ? fpsText(rate) : multipleText(i.multiple ?? 1);
    made.classList.toggle("off", !i.enabled);
    const pre = byId("m-rate-pre");
    pre.textContent = state.pre_blend.enabled ? fpsText(state.pre_blend.fps) : "Off";
    pre.classList.toggle("off", !state.pre_blend.enabled);
    byId("m-rate-out").textContent = recorded > 0 || state.blend.rate ? fpsText(outputFps(state, recorded)) : "";
  }

  // what the typed Interpolated fps works out to: the rate for a multiple, the multiple for a rate
  function paintEquals(): void {
    const typed = parseInterpolatedRate(input("m-fps").value);
    const recorded = host.recordedFps();
    let text = "";
    if (typed && recorded > 0) text = "multiple" in typed ? fpsText(typed.multiple * recorded) : multipleText(typed.fps / recorded);
    byId("m-fps-equals").textContent = text;
  }

  // changing any setting of a stage that is off turns it on: its rows are dimmed, not locked
  function wake(stage: Stage): void {
    if (!stageOn[stage]()) setStage(stage, true);
  }

  function commit(stage: Stage, change: () => void, line?: Element | null): void {
    lastLine = line?.closest<HTMLElement>(".export-setting-line") ?? null;
    change();
    wake(stage);
    paint();
    host.changed();
  }

  function number(id: string, fallback: number): number {
    const value = Number(input(id).value);
    return input(id).value.trim() !== "" && Number.isFinite(value) ? value : fallback;
  }

  // header words: Turn on opens the stage, Turn off leaves it open with its rows dimmed
  doc.getElementById("motionade-panels")?.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target : null;
    const act = target?.closest<HTMLButtonElement>("[data-stage-act]");
    if (act) {
      // the words sit in the header, which would open and close the panel too
      event.preventDefault();
      const stage = act.dataset.stageAct as Stage;
      const on = !stageOn[stage]();
      setStage(stage, on);
      if (on) byId<HTMLDetailsElement>(`m-${stage}-panel`).open = true;
      paint();
      host.changed();
      return;
    }
    const cell = target?.closest<HTMLButtonElement>("[data-dedup-mode]");
    if (cell) {
      commit("dedup", () => {
        state.deduplication.mode = cell.dataset.dedupMode === "custom" ? "custom" : "auto";
      });
      return;
    }
    const term = target?.closest<HTMLButtonElement>(".m-term");
    if (term) {
      // a name inside a label would otherwise flip the switch it names
      event.preventDefault();
      showHelp(term);
    }
  });

  const help = byId("m-help");
  let helpFor: HTMLButtonElement | null = null;
  // pressing a name closes its open help as a click outside the popover before the click arrives,
  // so the press decides whether the click opens it again
  let pressClosed: HTMLButtonElement | null = null;
  doc.defaultView?.addEventListener("pointerdown", (event) => {
    const term = event.target instanceof Element ? event.target.closest<HTMLButtonElement>(".m-term") : null;
    pressClosed = term && term === helpFor && help.matches(":popover-open") ? term : null;
  }, true);
  doc.addEventListener("keydown", () => { pressClosed = null; }, true);
  function showHelp(term: HTMLButtonElement): void {
    const text = HELP[term.dataset.help ?? ""];
    if (!text) return;
    if (pressClosed === term) {
      pressClosed = null;
      if (help.matches(":popover-open")) help.hidePopover();
      return;
    }
    if (helpFor === term && help.matches(":popover-open")) {
      help.hidePopover();
      return;
    }
    helpFor?.setAttribute("aria-expanded", "false");
    helpFor = term;
    byId("m-help-title").textContent = text[0];
    byId("m-help-text").textContent = text[1];
    const note = byId("m-help-note");
    note.textContent = text[2] ?? "";
    note.hidden = !text[2];
    if (!help.matches(":popover-open")) help.showPopover();
    term.setAttribute("aria-expanded", "true");
    const box = term.getBoundingClientRect();
    const width = help.offsetWidth;
    help.style.left = `${Math.max(8, Math.min(box.left, doc.documentElement.clientWidth - width - 8))}px`;
    help.style.top = `${box.bottom + 6}px`;
  }
  // the popover is placed once under its name, so it closes rather than float away when the Inspector scrolls
  const closeHelp = () => help.hidePopover();
  help.addEventListener("toggle", (event) => {
    if ((event as ToggleEvent).newState === "closed") {
      helpFor?.setAttribute("aria-expanded", "false");
      helpFor = null;
      doc.removeEventListener("scroll", closeHelp, true);
      doc.defaultView?.removeEventListener("resize", closeHelp);
    } else {
      doc.addEventListener("scroll", closeHelp, { capture: true, passive: true });
      doc.defaultView?.addEventListener("resize", closeHelp);
    }
  });

  const fields: ReadonlyArray<readonly [string, Stage, () => void]> = [
    ["m-dedup-threshold", "dedup", () => { state.deduplication.threshold = number("m-dedup-threshold", state.deduplication.threshold); }],
    ["m-speed", "interp", () => { state.interpolation.speed = select("m-speed").value; }],
    ["m-tuning", "interp", () => { state.interpolation.tuning = select("m-tuning").value; }],
    ["m-gpu", "interp", () => { state.interpolation.gpu = input("m-gpu").checked; }],
    ["m-half", "interp", () => { state.interpolation.half_size = input("m-half").checked; }],
    ["m-gpu-search", "interp", () => { state.interpolation.gpu_search = input("m-gpu-search").checked; }],
    ["m-block", "interp", () => {
      const value = select("m-block").value;
      if (value) state.interpolation.block_size = Number(value);
      else delete state.interpolation.block_size;
    }],
    ["m-algorithm", "interp", () => {
      const value = select("m-algorithm").value;
      if (value) state.interpolation.algorithm = Number(value);
      else delete state.interpolation.algorithm;
    }],
    ["m-mask-area", "interp", () => {
      const raw = input("m-mask-area").value.trim();
      if (raw === "") delete state.interpolation.mask_area;
      else state.interpolation.mask_area = Math.round(number("m-mask-area", 0));
    }],
    ["m-scene", "interp", () => { state.interpolation.scene_blend = input("m-scene").checked; }],
    ["m-manual", "interp", () => {
      if (input("m-manual").checked) {
        // manual strings start from what the rows make
        state.interpolation.manual = {
          super: input("m-super").value || preview?.strings?.super || "{}",
          vectors: input("m-vectors").value || preview?.strings?.vectors || "{}",
          smooth: input("m-smooth").value || preview?.strings?.smooth || "{}",
        };
      } else {
        delete state.interpolation.manual;
      }
    }],
    ...(["super", "vectors", "smooth"] as const).map((key) => [`m-${key}`, "interp" as Stage, () => {
      if (state.interpolation.manual) state.interpolation.manual[key] = input(`m-${key}`).value;
    }] as const),
    ["m-pre-fps", "preblend", () => { state.pre_blend.fps = Math.round(number("m-pre-fps", state.pre_blend.fps)); }],
    ["m-pre-frames", "preblend", () => { state.pre_blend.frames = Math.round(number("m-pre-frames", state.pre_blend.frames)); }],
    ["m-pre-weighting", "preblend", () => { state.pre_blend.weighting = select("m-pre-weighting").value; }],
    ["m-blend-rate", "blend", () => {
      const value = Number(select("m-blend-rate").value);
      if (value > 0) state.blend.rate = { num: value, den: 1 };
      else delete state.blend.rate;
    }],
    ["m-blend-amount", "blend", () => { state.blend.amount = number("m-blend-amount", state.blend.amount); }],
    ["m-blend-weighting", "blend", () => { state.blend.weighting = select("m-blend-weighting").value; }],
    ["m-blend-weights", "blend", () => {
      const weights = parseWeights(input("m-blend-weights").value);
      state.blend.custom_weights = weights.every((weight) => Number.isFinite(weight)) ? weights : state.blend.custom_weights;
    }],
    ["m-sharpen-strength", "sharpen", () => { state.sharpening.strength = number("m-sharpen-strength", state.sharpening.strength); }],
  ];
  for (const [id, stage, change] of fields) {
    const field = doc.getElementById(id);
    const kind = field instanceof HTMLSelectElement || (field instanceof HTMLInputElement && field.type === "checkbox") ? "change" : "input";
    field?.addEventListener(kind, () => {
      if (kind === "input") typing = true;
      commit(stage, change, field);
    });
    // a typed number settles to what was kept once the field is left
    if (kind === "input") field?.addEventListener("change", () => { settle(); paint(); });
  }

  // Interpolated fps changes only for a value it can read; a field left empty goes back to it
  const fps = input("m-fps");
  fps.addEventListener("input", () => {
    typing = true;
    paintEquals();
    const typed = parseInterpolatedRate(fps.value);
    if (!typed) return;
    commit("interp", () => {
      const i = state.interpolation;
      if ("multiple" in typed) i.multiple = typed.multiple;
      else {
        delete i.multiple;
        i.fps = Math.round(typed.fps);
      }
    }, fps);
  });
  fps.addEventListener("change", () => {
    if (fps.value.trim() !== "" && !parseInterpolatedRate(fps.value)) {
      typing = false;
      heldError = "";
      showError(UNREAD_RATE);
      return;
    }
    // nothing typed puts the last rate back, which the page's own note was about
    if (fps.value.trim() === "" && error.textContent === UNREAD_RATE) showError("");
    settle();
    paint();
  });
  fps.addEventListener("keydown", (event) => {
    if (event.key === "Enter") fps.dispatchEvent(new Event("change"));
  });

  // the field was left or confirmed, so an error held back while typing can show now
  function settle(): void {
    typing = false;
    if (heldError) showError(heldError);
    heldError = "";
  }

  function showError(message: string): void {
    error.textContent = message;
    error.hidden = !message;
    if (!message) return;
    const line = lastLine?.isConnected && lastLine.closest("details")?.open ? lastLine : null;
    if (line) line.after(error);
    else errorHome?.before(error);
  }

  return {
    apply(settings) {
      state = settings ? structuredClone(settings) : defaultMotionade();
      paint();
    },
    read() {
      return structuredClone(state);
    },
    setActive(on) {
      active = on;
      doc.body.classList.toggle("task-motionade", on);
      byId("motionade-panels").hidden = !on;
      byId("motionade-rates").hidden = !on;
      byId("motionade-fps-note").hidden = !on;
      if (on) paint();
    },
    setPreview(next) {
      preview = next;
      if (active) paint();
    },
    setBackendError(message) {
      // a new error waits for the field to be left; one already showing follows what is typed
      if (message && typing && error.hidden) {
        heldError = message;
        return;
      }
      heldError = "";
      showError(message);
    },
    paintRates,
  };
}
