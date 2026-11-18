import type { BackendClient, PlanRequest } from "../../backend/types.ts";
import type { ComparePreviewPayload } from "../../backend/compare-types.ts";
import { installLutCompare, lutInset } from "./lut-compare.ts";

/** How long the piece is; the backend makes it this long unless the export is shorter. */
export const COMPARE_SECONDS = 3;
// a new piece is made once the settings or the paused playhead have stayed put this long
const SETTLE_MS = 500;
// while playing, the piece is put back in step only when it drifts further than this
const PLAYING_DRIFT = 0.12;
const PAUSED_DRIFT = 0.02;
// how often Motionade's frame count is asked for while its piece is made
const PROGRESS_MS = 200;

interface ExportSegment {
  readonly start: number;
  readonly end: number;
  readonly timeline_start?: number;
}

/**
 * Seconds into the export for a playhead time, or null where the export has nothing (a cut
 * between segments that were never moved). A placed timeline's time is the export's time; one
 * whose segments were never moved shows source time, and the export runs them back to back.
 */
export function exportTimeAt(segments: readonly ExportSegment[] | null, time: number): number | null {
  if (!segments?.length || segments[0]!.timeline_start !== undefined) return time;
  let elapsed = 0;
  for (const segment of segments) {
    if (time >= segment.start && time < segment.end) return elapsed + time - segment.start;
    elapsed += segment.end - segment.start;
  }
  return null;
}

/** Seconds into the piece for an export time, or null outside it. */
export function pieceTimeAt(piece: { start: number; seconds: number }, exportTime: number | null): number | null {
  if (exportTime === null) return null;
  const local = exportTime - piece.start;
  return local >= 0 && local < piece.seconds ? local : null;
}

// what changes Motionade's picture. Its piece skips the export's encoder, so the size, encoder and
// sound settings don't need a new one
const MOTIONADE_PICTURE_FIELDS = [
  "source",
  "profile_id",
  "segments",
  "transform",
  "resolution_mode",
  "custom_width",
  "custom_height",
  "short_side",
  "scaler",
  "lut",
  "motionade",
] as const;

/** Tells two export requests apart by what Compare would show for them. */
export function compareKey(request: PlanRequest): string {
  const fields = request as Record<string, unknown>;
  if (fields["motionade"]) {
    return JSON.stringify(MOTIONADE_PICTURE_FIELDS.map((field) => fields[field] ?? null));
  }
  const { _request_id: _ignored, ...rest } = fields;
  return JSON.stringify(rest);
}

export interface ExportCompareHost {
  readonly document: Document;
  /** the preview's video element, whose picture the piece covers */
  readonly video: HTMLVideoElement;
  readonly client: () => BackendClient;
  /** the export request of the selected video as it would be queued, or null when it can't be */
  readonly request: () => PlanRequest | null;
  /** what the export aims for, for the label ("10 MB"), or empty */
  readonly aim: () => string;
  readonly playhead: () => number;
  readonly playing: () => boolean;
  /** Compare turned on or off */
  readonly onChange?: (on: boolean) => void;
}

export interface ExportCompare {
  readonly on: () => boolean;
  /** turns Compare on or off; with no argument, flips it */
  toggle(on?: boolean): void;
  /** the settings or the selected video may have changed */
  refresh(): void;
}

interface Piece extends ComparePreviewPayload {
  readonly key: string;
}

export function installExportCompare(host: ExportCompareHost): ExportCompare {
  const doc = host.document;
  const button = doc.getElementById("btn-compare") as HTMLButtonElement | null;
  const layer = doc.getElementById("export-compare-video") as HTMLVideoElement | null;
  const still = doc.getElementById("export-compare-still") as HTMLImageElement | null;
  const stage = doc.getElementById("export-compare-stage");
  const stageWords = doc.createElement("span");
  const stageDetail = doc.createElement("small");
  const stageAction = doc.createElement("button");
  stageAction.type = "button";
  stageAction.className = "preview-status-retry";
  stageDetail.hidden = true;
  stageAction.hidden = true;
  stage?.replaceChildren(stageWords, stageDetail, stageAction);
  let runStageAction: (() => void) | null = null;
  stageAction.addEventListener("click", () => runStageAction?.());
  const name = doc.getElementById("export-compare-name");
  let shown = false;
  let split = 0.5;
  let piece: Piece | null = null;
  // the piece being made, by its request; a newer request or turning Compare off drops it
  let making = "";
  let ticket = 0;
  // Stop was pressed: nothing is made again until it is asked for
  let stopped = false;
  let stillUrl = "";
  let timer = 0;
  let frame = 0;
  // the request and export time a piece was last asked for while the playhead is outside it
  let waitingFor = "";
  // the settings the stage's words are about; other settings make them stale
  let stageFor = "";
  // the export request is read again at most this often while Compare shows, and at once when
  // the settings change; building it every frame would cost more than the preview
  let current: { request: PlanRequest; key: string } | null = null;
  let readAt = -Infinity;

  function currentRequest(): { request: PlanRequest; key: string } | null {
    const now = performance.now();
    if (now - readAt > 300) {
      readAt = now;
      const request = host.request();
      current = request ? { request, key: compareKey(request) } : null;
    }
    return current;
  }

  const divider = installLutCompare({
    document: doc,
    video: host.video,
    onSplit: (next) => {
      split = next;
      placeClip();
    },
    ids: { root: "export-compare", divider: "export-compare-divider", name: "export-compare-name" },
  });

  function placeClip(): void {
    const inset = lutInset(null, split);
    if (layer) layer.style.clipPath = inset;
    if (still) still.style.clipPath = inset;
  }

  // the button stays the same element while the count changes, so a press isn't lost
  function setStage(text: string, detail = "", action?: { label: string; run: () => void }, counting = false): void {
    if (!stage) return;
    if (stageWords.textContent !== text) stageWords.textContent = text;
    stageDetail.textContent = detail;
    stageDetail.hidden = !detail;
    stageAction.textContent = action?.label ?? "";
    stageAction.hidden = !action;
    runStageAction = action?.run ?? null;
    // a count that changes several times a second isn't read out
    stage.setAttribute("aria-live", counting ? "off" : "polite");
    stage.hidden = !text;
  }

  function hideStill(): void {
    stillUrl = "";
    if (!still) return;
    still.hidden = true;
    still.removeAttribute("src");
  }

  function showStill(url: string): void {
    if (!still || url === stillUrl) return;
    stillUrl = url;
    still.src = url;
    void still.decode().then(
      () => {
        if (stillUrl === url && shown) still.hidden = false;
      },
      () => {},
    );
  }

  function isMotionade(request: PlanRequest | null): boolean {
    return Boolean((request as Record<string, unknown> | null)?.["motionade"]);
  }

  function label(request = host.request()): string {
    if (isMotionade(request)) return "Motionade";
    const aim = host.aim();
    return aim ? `Export · ${aim}` : "Export";
  }

  function nameButton(request: PlanRequest | null): void {
    if (!button) return;
    const text = isMotionade(request) ? "Compare with Motionade" : "Compare with the export";
    if (button.getAttribute("aria-label") === text) return;
    button.setAttribute("aria-label", text);
    button.dataset.tip = text;
  }

  function dropPiece(): void {
    piece = null;
    if (layer) {
      layer.hidden = true;
      layer.pause();
      layer.removeAttribute("src");
      layer.load();
    }
  }

  function stopMaking(): void {
    ticket++;
    making = "";
    stopped = true;
    waitingFor = "";
    clearTimeout(timer);
    timer = 0;
    dropPiece();
    void host.client().cancelComparePreview();
    setStage("Preview stopped", "", { label: "Make preview", run: makeAgain });
  }

  function makeAgain(): void {
    stopped = false;
    waitingFor = "";
    hideStill();
    setStage("Making preview");
  }

  // Motionade's piece takes seconds: its frame at the playhead comes first, then the count
  async function followFrames(mine: number, verb: string): Promise<void> {
    const stop = { label: "Stop", run: stopMaking };
    setStage(`${verb} preview · frame at the playhead`, "", stop);
    while (mine === ticket && shown) {
      const result = await host.client().comparePreviewProgress();
      if (mine !== ticket || !shown) return;
      if (result.ok && result.value.piece === mine && making) {
        const { made, total, still_url: url } = result.value;
        if (url) showStill(url);
        if (url || made > 0) setStage(`${verb} preview · ${made} of ${total} frames`, "", stop, true);
      }
      await new Promise((done) => window.setTimeout(done, PROGRESS_MS));
      if (!making) return;
    }
  }

  async function make(request: PlanRequest, key: string, at: number): Promise<void> {
    const mine = ++ticket;
    making = key;
    stageFor = key;
    hideStill();
    if (isMotionade(request)) void followFrames(mine, piece ? "Updating" : "Making");
    else setStage("Making preview");
    const result = await host.client().makeComparePreview({ plan: request, at, piece: mine });
    if (mine !== ticket || !shown) return;
    making = "";
    if (!result.ok) {
      const code = result.error.code;
      if (code === "CANCELLED") return;
      dropPiece();
      hideStill();
      if (code === "EXPORT_RUNNING") setStage("After export");
      else setStage("Couldn’t make the preview", result.error.message);
      return;
    }
    piece = { ...result.value, key };
    if (layer) {
      layer.src = piece.url;
      layer.hidden = true;
    }
    setStage("Making preview");
  }

  // a piece for these settings at the playhead, once they have stayed put; nothing while one is
  // already on its way for them
  function schedule(request: PlanRequest, key: string, at: number): void {
    const wanted = `${key}@${at.toFixed(2)}`;
    if (wanted === waitingFor) return;
    waitingFor = wanted;
    clearTimeout(timer);
    timer = window.setTimeout(() => {
      timer = 0;
      if (shown) void make(request, key, at);
    }, SETTLE_MS);
  }

  function follow(): void {
    frame = 0;
    if (!shown) return;
    frame = requestAnimationFrame(follow);
    const read = currentRequest();
    if (!read) {
      // another task or no readable video: there is no export to compare
      toggle(false);
      return;
    }
    const { request, key } = read;
    const segments = (request["segments"] as ExportSegment[] | null | undefined) ?? null;
    const at = exportTimeAt(segments, host.playhead());
    const local = piece && piece.key === key ? pieceTimeAt(piece, at) : null;
    if (piece && local !== null && layer) {
      waitingFor = "";
      clearTimeout(timer);
      timer = 0;
      if (layer.hidden && layer.readyState >= 2) {
        layer.hidden = false;
        hideStill();
        setStage("");
      }
      if (host.playing()) {
        if (layer.paused) void layer.play().catch(() => {});
        if (Math.abs(layer.currentTime - local) > PLAYING_DRIFT) layer.currentTime = local;
      } else {
        if (!layer.paused) layer.pause();
        if (!layer.seeking && Math.abs(layer.currentTime - local) > PAUSED_DRIFT) layer.currentTime = local;
      }
      return;
    }
    // outside the piece, or the settings changed: the export side waits for a new one
    if (layer && !layer.hidden) {
      layer.hidden = true;
      layer.pause();
    }
    if (at === null || making === key || stopped) return;
    if (stageFor !== key) setStage("");
    // a playing preview carries on, and the piece is made where it stops
    if (!host.playing()) schedule(request, key, at);
  }

  function show(): void {
    shown = true;
    stopped = false;
    waitingFor = "";
    if (name) name.textContent = label();
    divider.show(split, label());
    placeClip();
    if (!frame) frame = requestAnimationFrame(follow);
  }

  function hide(): void {
    shown = false;
    stopped = false;
    ticket++;
    making = "";
    waitingFor = "";
    clearTimeout(timer);
    timer = 0;
    if (frame) cancelAnimationFrame(frame);
    frame = 0;
    divider.hide();
    setStage("");
    dropPiece();
    hideStill();
    void host.client().cancelComparePreview();
  }

  function toggle(next = !shown): void {
    if (next === shown) return;
    if (next && !host.request()) return;
    if (next) show();
    else hide();
    button?.setAttribute("aria-pressed", String(shown));
    host.onChange?.(shown);
  }

  function refresh(): void {
    readAt = -Infinity;
    const request = host.request();
    if (button) button.disabled = !request;
    nameButton(request);
    if (!request && shown) {
      toggle(false);
      return;
    }
    if (shown) {
      const text = label(request);
      if (name && name.textContent !== text) name.textContent = text;
    }
  }

  return { on: () => shown, toggle, refresh };
}
