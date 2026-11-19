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
// playback goes back to the piece's start within this far of its end; a jump further past it is
// the user seeking away
const LOOP_EARLY = 0.04;
const LOOP_LATE = 0.25;
// a seek takes a moment to show in the playhead, so it isn't asked for again meanwhile
const LOOP_SETTLE_MS = 150;
// how long before a chunk ends the next one starts loading, while playing
const PRELOAD_SECONDS = 1;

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
  return fullKey(request);
}

function fullKey(request: PlanRequest): string {
  const { _request_id: _ignored, ...rest } = request as Record<string, unknown>;
  return JSON.stringify(rest);
}

export interface PieceRange {
  readonly start: number;
  readonly seconds: number;
}

/** Where a stretch of the export sits on the timeline; a cut splits it into several spans. */
export function pieceSpans(
  segments: readonly ExportSegment[] | null,
  range: PieceRange,
): { start: number; end: number }[] {
  const end = range.start + range.seconds;
  if (!segments?.length || segments[0]!.timeline_start !== undefined) return [{ start: range.start, end }];
  const spans: { start: number; end: number }[] = [];
  let elapsed = 0;
  for (const segment of segments) {
    const length = segment.end - segment.start;
    const low = Math.max(elapsed, range.start);
    const high = Math.min(elapsed + length, end);
    if (high > low) spans.push({ start: segment.start + low - elapsed, end: segment.start + high - elapsed });
    elapsed += length;
  }
  return spans;
}

/** Whether playback running through the export has just reached the end of the piece. */
export function reachedPieceEnd(range: PieceRange, exportTime: number | null): boolean {
  if (exportTime === null) return false;
  const end = range.start + range.seconds;
  return exportTime >= end - LOOP_EARLY && exportTime < end + LOOP_LATE;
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
  /** whether the export aims for a size or holds a quality level */
  readonly goal: () => "size" | "quality";
  readonly playhead: () => number;
  readonly playing: () => boolean;
  /** moves playback to a timeline time and keeps it playing */
  readonly continueAt: (time: number) => void;
  /** the timeline's length, which the band on the ruler is placed against */
  readonly duration: () => number;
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

interface Piece extends Pick<ComparePreviewPayload, "url" | "start" | "seconds"> {
  readonly key: string;
  // Motionade: the request whose real encode this is, empty for the quick version
  readonly encodedFor: string;
}

// a stretch of Motionade's preview that is ready, quick first and encoded once that is done
interface PreviewChunk {
  readonly index: number;
  readonly start: number;
  readonly seconds: number;
  readonly quick: string;
  encoded: string;
  encodedFor: string;
}

export function installExportCompare(host: ExportCompareHost): ExportCompare {
  const doc = host.document;
  const button = doc.getElementById("btn-compare") as HTMLButtonElement | null;
  let layer = doc.getElementById("export-compare-video") as HTMLVideoElement | null;
  // the next picture loads here, so the one on screen stays until it can take over
  let incoming = doc.getElementById("export-compare-video-next") as HTMLVideoElement | null;
  let incomingUrl = "";
  let loadTicket = 0;
  let loading = "";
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
  // Motionade's preview shows either the motion alone or the export's real encode of it
  const versions = doc.getElementById("export-compare-view");
  const sizeChoice = versions?.querySelector<HTMLButtonElement>('[data-view="size"]') ?? null;
  // a size changes the picture a lot, so it is shown and encoded by itself; a quality level looks
  // nearly like the motion alone, so it is encoded only when asked for. A choice is kept per goal
  const chosen: Record<"size" | "quality", "motion" | "size"> = { size: "size", quality: "motion" };
  const version = (): "motion" | "size" => chosen[host.goal()];
  versions?.addEventListener("click", (event) => {
    const choice = (event.target as Element).closest<HTMLButtonElement>("[data-view]");
    if (!choice) return;
    chosen[host.goal()] = choice.dataset.view === "motion" ? "motion" : "size";
    paintName();
    paintStatus();
  });
  let shown = false;
  let split = 0.5;
  let piece: Piece | null = null;
  // the piece being made, by its request; a newer request or turning Compare off drops it
  let making = "";
  let ticket = 0;
  // Stop was pressed: nothing is made again until it is asked for
  let stopped = false;
  let stillUrl = "";
  // Motionade's preview: one run that goes on past its first chunk while the page plays it
  let session = 0;
  let sessionKey = "";
  let sessionStart = 0;
  let sessionSeconds = 0;
  let chunkSeconds = 0;
  let chunks: PreviewChunk[] = [];
  let rendering = false;
  let madeFrames = 0;
  let totalFrames = 0;
  // the chunk being encoded with the export's settings, one at a time
  let encodingChunk: number | null = null;
  let encodeTicket = 0;
  let encodeRefused = "";
  let encodeNote: { text: string; detail: string } | null = null;
  let lastFull = "";
  let fullChangedAt = -Infinity;
  const band = doc.getElementById("compare-band");
  let looping = false;
  let wasPlaying = false;
  let loopedAt = -Infinity;
  let timer = 0;
  let frame = 0;
  // the request and export time a piece was last asked for while the playhead is outside it
  let waitingFor = "";
  // the settings the stage's words are about; other settings make them stale
  let stageFor = "";
  // the export request is read again at most this often while Compare shows, and at once when
  // the settings change; building it every frame would cost more than the preview
  let current: { request: PlanRequest; key: string; full: string } | null = null;
  let readAt = -Infinity;

  function currentRequest(): { request: PlanRequest; key: string; full: string } | null {
    const now = performance.now();
    if (now - readAt > 300) {
      readAt = now;
      const request = host.request();
      current = request ? { request, key: compareKey(request), full: fullKey(request) } : null;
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
    for (const picture of [layer, incoming, still]) {
      if (picture) picture.style.clipPath = inset;
    }
  }

  // the button stays the same element while the count changes, so a press isn't lost
  function setStage(text: string, detail = "", action?: { label: string; run: () => void }, counting = false): void {
    if (!stage) return;
    if (stageWords.textContent !== text) stageWords.textContent = text;
    if (stageDetail.textContent !== detail) stageDetail.textContent = detail;
    stageDetail.hidden = !detail;
    const label = action?.label ?? "";
    if (stageAction.textContent !== label) stageAction.textContent = label;
    stageAction.hidden = !action;
    runStageAction = action?.run ?? null;
    // a count that changes several times a second isn't read out
    const live = counting ? "off" : "polite";
    if (stage.getAttribute("aria-live") !== live) stage.setAttribute("aria-live", live);
    if (stage.hidden !== !text) stage.hidden = !text;
  }

  function readySeconds(): number {
    return chunks.reduce((sum, chunk) => sum + chunk.seconds, 0);
  }

  function readyRange(): PieceRange | null {
    return session && chunks.length ? { start: sessionStart, seconds: readySeconds() } : null;
  }

  function chunkAt(at: number | null): PreviewChunk | null {
    if (at === null) return null;
    return chunks.find((chunk) => at >= chunk.start && at < chunk.start + chunk.seconds) ?? null;
  }

  // what the ruler shows: every ready chunk, and the one being made
  function bandChunks(): { start: number; seconds: number; state: string; fill: number }[] {
    const parts = chunks.map((chunk) => ({
      start: chunk.start,
      seconds: chunk.seconds,
      state: chunk.encoded ? "encoded" : "quick",
      fill: 1,
    }));
    const left = sessionSeconds - readySeconds();
    if (session && rendering && chunkSeconds > 0 && left > 0.001) {
      const perChunk = sessionSeconds > 0 ? (totalFrames * chunkSeconds) / sessionSeconds : 0;
      const before = chunks.length * perChunk;
      parts.push({
        start: sessionStart + readySeconds(),
        seconds: Math.min(chunkSeconds, left),
        state: "making",
        fill: perChunk > 0 ? Math.max(0, Math.min(1, (madeFrames - before) / perChunk)) : 0,
      });
    }
    return parts;
  }

  function paintBand(): void {
    if (!band) return;
    const request = current?.request ?? host.request();
    const duration = host.duration();
    const parts = shown && session && request && duration > 0 ? bandChunks() : [];
    if (!parts.length) {
      band.hidden = true;
      return;
    }
    const segments = (request?.["segments"] as ExportSegment[] | null | undefined) ?? null;
    const spans = parts.flatMap((part) => {
      let left = part.fill * part.seconds;
      return pieceSpans(segments, part).map((span) => {
        const seconds = span.end - span.start;
        const share = seconds > 0 ? Math.min(1, left / seconds) : 0;
        left = Math.max(0, left - seconds);
        return { ...span, state: part.state, share };
      });
    });
    while (band.children.length > spans.length) band.lastElementChild?.remove();
    while (band.children.length < spans.length) {
      const part = doc.createElement("div");
      part.className = "compare-band-span";
      part.append(doc.createElement("i"));
      band.append(part);
    }
    spans.forEach((span, index) => {
      const part = band.children[index] as HTMLElement;
      const left = `${(span.start / duration) * 100}%`;
      const width = `${((span.end - span.start) / duration) * 100}%`;
      if (part.style.left !== left) part.style.left = left;
      if (part.style.width !== width) part.style.width = width;
      if (part.dataset.state !== span.state) part.dataset.state = span.state;
      const fill = part.firstElementChild as HTMLElement;
      const filled = span.state === "making" ? `${span.share * 100}%` : "";
      if (fill.style.width !== filled) fill.style.width = filled;
    });
    band.hidden = false;
  }

  function endSession(): void {
    session = 0;
    sessionKey = "";
    sessionStart = 0;
    sessionSeconds = 0;
    chunkSeconds = 0;
    chunks = [];
    rendering = false;
    madeFrames = 0;
    totalFrames = 0;
    encodingChunk = null;
    encodeTicket++;
    encodeRefused = "";
    encodeNote = null;
    looping = false;
    paintBand();
  }

  // what the status under the name says once the first chunk is there
  function paintStatus(): void {
    if (!session || making) return;
    const here = chunkAt(exportTimeAt(currentSegments(), host.playhead()));
    // the picture asked for isn't on screen yet: that comes first
    const waiting = version() === "size" && here !== null && encodeRefused !== lastFull
      && (here.encodedFor !== lastFull || (loading !== "" && !loading.startsWith("|")));
    if (waiting) {
      const aim = host.aim();
      setStage(aim ? `Encoding at ${aim}` : "Encoding preview");
    } else if (encodeNote) {
      setStage(encodeNote.text, encodeNote.detail);
    } else if (rendering) {
      const made = Math.round(readySeconds());
      const whole = Math.round(sessionSeconds);
      setStage(`Making more · ${made} of ${whole} s`, "", { label: "Stop", run: stopRendering }, true);
    } else {
      setStage("");
    }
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

  function clearVideo(video: HTMLVideoElement | null): void {
    if (!video) return;
    video.hidden = true;
    video.pause();
    video.removeAttribute("src");
    video.load();
  }

  function paintName(): void {
    const request = host.request();
    const text = label(request);
    if (name && name.textContent !== text) name.textContent = text;
    const choosing = isMotionade(request);
    if (name && name.hidden !== choosing) name.hidden = choosing;
    if (versions && versions.hidden !== !choosing) versions.hidden = !choosing;
    for (const button of versions?.querySelectorAll<HTMLButtonElement>("[data-view]") ?? []) {
      const pressed = String(button.dataset.view === version());
      if (button.getAttribute("aria-pressed") !== pressed) button.setAttribute("aria-pressed", pressed);
    }
    const target = host.aim() || "Export";
    if (sizeChoice && sizeChoice.textContent !== target) {
      sizeChoice.textContent = target;
      sizeChoice.dataset.label = target;
    }
  }

  function dropPiece(): void {
    piece = null;
    loading = "";
    incomingUrl = "";
    loadTicket++;
    clearVideo(layer);
    clearVideo(incoming);
    paintName();
  }

  function loadIncoming(url: string): void {
    if (!incoming || incomingUrl === url) return;
    incomingUrl = url;
    incoming.hidden = true;
    incoming.src = url;
  }

  // a chunk's picture takes over from what is on screen, at the same moment of the video
  function showChunk(chunk: PreviewChunk): void {
    const encoded = version() === "size" && chunk.encoded !== "";
    const url = encoded ? chunk.encoded : chunk.quick;
    const encodedFor = encoded ? chunk.encodedFor : "";
    const wanted = `${encodedFor}|${url}`;
    const video = incoming;
    if (!video || !layer || loading === wanted) return;
    if (piece && piece.start === chunk.start && piece.url === url && piece.encodedFor === encodedFor) return;
    loading = wanted;
    paintStatus();
    const mine = ++loadTicket;
    const next: Piece = {
      url,
      start: chunk.start,
      seconds: chunk.seconds,
      key: sessionKey,
      encodedFor,
    };
    const finish = (): void => {
      if (mine !== loadTicket || !shown) return;
      const outgoing = layer;
      piece = next;
      layer = video;
      incoming = outgoing;
      incomingUrl = "";
      loading = "";
      video.hidden = false;
      clearVideo(outgoing);
      hideStill();
      paintName();
      paintStatus();
    };
    const ready = (): void => {
      if (mine !== loadTicket || !shown) return;
      const at = exportTimeAt(currentSegments(), host.playhead());
      const target = at === null ? 0 : Math.max(0, at - chunk.start);
      if (Math.abs(video.currentTime - target) <= PAUSED_DRIFT) {
        finish();
        return;
      }
      video.addEventListener("seeked", finish, { once: true });
      video.currentTime = target;
    };
    loadIncoming(url);
    if (video.readyState >= 2) ready();
    else video.addEventListener("canplay", ready, { once: true });
  }

  function currentSegments(): ExportSegment[] | null {
    return (current?.request["segments"] as ExportSegment[] | null | undefined) ?? null;
  }

  async function encodeChunk(request: PlanRequest, full: string, chunk: PreviewChunk): Promise<void> {
    const mine = ++encodeTicket;
    const owner = session;
    encodingChunk = chunk.index;
    encodeNote = null;
    paintStatus();
    const result = await host.client().makeComparePreview({
      plan: request,
      at: chunk.start,
      piece: owner,
      encoded: true,
      chunk: chunk.index,
    });
    if (mine !== encodeTicket || owner !== session || !shown) return;
    encodingChunk = null;
    if (result.ok) {
      chunk.encoded = result.value.url;
      chunk.encodedFor = full;
    } else {
      // the quick picture stays; asking again would only be refused again
      encodeRefused = full;
      const code = result.error.code;
      if (code === "EXPORT_RUNNING") encodeNote = { text: "After export", detail: "" };
      else if (code !== "CANCELLED") encodeNote = { text: "Couldn’t encode the preview", detail: result.error.message };
    }
    paintBand();
    paintStatus();
  }

  // only what is being looked at is encoded: the chunk at the playhead and, while playing, the
  // one after it. Encoding one takes less time than playing it, so playback stays behind
  function encodeNext(request: PlanRequest, full: string, at: number | null): void {
    const now = performance.now();
    if (full !== lastFull) {
      lastFull = full;
      fullChangedAt = now;
      encodeRefused = "";
      encodeNote = null;
    }
    if (version() !== "size" || encodingChunk !== null || making || encodeRefused === full) return;
    // a size being dragged settles before anything is encoded for it
    if (chunks.some((chunk) => chunk.encoded) && now - fullChangedAt < SETTLE_MS) return;
    const here = chunkAt(at);
    const due = (chunk: PreviewChunk): boolean => chunk.encodedFor !== full;
    const following = here && host.playing() ? chunks[here.index + 1] : undefined;
    const chunk = here && due(here) ? here : following && due(following) ? following : null;
    if (chunk) void encodeChunk(request, full, chunk);
  }

  function stopRendering(): void {
    rendering = false;
    void host.client().stopComparePreview();
    paintBand();
    paintStatus();
  }

  function stopMaking(): void {
    ticket++;
    making = "";
    stopped = true;
    waitingFor = "";
    clearTimeout(timer);
    timer = 0;
    dropPiece();
    endSession();
    void host.client().cancelComparePreview();
    setStage("Preview stopped", "", { label: "Make preview", run: makeAgain });
  }

  function makeAgain(): void {
    stopped = false;
    waitingFor = "";
    hideStill();
    setStage("Making preview");
  }

  // Motionade's preview takes seconds: its frame at the playhead comes first, then the count,
  // and the later chunks arrive here while the first already plays
  async function followFrames(mine: number, verb: string): Promise<void> {
    const stop = { label: "Stop", run: stopMaking };
    setStage(`${verb} preview · frame at the playhead`, "", stop);
    while (mine === session && shown) {
      const result = await host.client().comparePreviewProgress();
      if (mine !== session || !shown) return;
      const value = result.ok && result.value.piece === mine ? result.value : null;
      if (value) {
        sessionStart = value.start;
        sessionSeconds = value.seconds;
        chunkSeconds = value.chunk_seconds;
        madeFrames = value.made;
        totalFrames = value.total;
        for (const chunk of value.chunks.slice(chunks.length)) {
          chunks.push({ ...chunk, quick: chunk.url, encoded: "", encodedFor: "" });
        }
        if (making && value.still_url) showStill(value.still_url);
        if (making && (value.still_url || value.made > 0)) {
          const frames = Math.min(value.made, Math.round(value.total * (value.chunk_seconds / (value.seconds || 1))));
          const inFirst = Math.round(value.total * (value.chunk_seconds / (value.seconds || 1)));
          setStage(`${verb} preview · ${frames} of ${inFirst} frames`, "", stop, true);
        }
      }
      if (!making && (!value || !value.rendering)) {
        rendering = false;
        paintBand();
        paintStatus();
        return;
      }
      paintBand();
      paintStatus();
      await new Promise((done) => window.setTimeout(done, PROGRESS_MS));
    }
  }

  async function make(request: PlanRequest, key: string, at: number): Promise<void> {
    const mine = ++ticket;
    const motionade = isMotionade(request);
    endSession();
    making = key;
    stageFor = key;
    hideStill();
    if (motionade) {
      const verb = piece ? "Updating" : "Making";
      // the old picture is for other settings or another place
      dropPiece();
      session = mine;
      sessionKey = key;
      rendering = true;
      void followFrames(mine, verb);
    } else {
      setStage("Making preview");
    }
    const result = await host.client().makeComparePreview({ plan: request, at, piece: mine });
    if (mine !== ticket || !shown) return;
    making = "";
    if (!result.ok) {
      const code = result.error.code;
      if (code === "CANCELLED") return;
      dropPiece();
      hideStill();
      endSession();
      if (code === "EXPORT_RUNNING") setStage("After export");
      else setStage("Couldn’t make the preview", result.error.message);
      return;
    }
    if (motionade) {
      const { start, seconds, url } = result.value;
      if (!chunks.length) {
        chunks.push({ index: 0, start, seconds, quick: url, encoded: "", encodedFor: "" });
      }
      if (!chunkSeconds) {
        sessionStart = start;
        sessionSeconds = seconds;
        chunkSeconds = seconds;
      }
      paintBand();
      paintStatus();
      return;
    }
    piece = { ...result.value, key, encodedFor: "" };
    clearVideo(incoming);
    if (layer) {
      layer.src = piece.url;
      layer.hidden = true;
    }
    paintName();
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

  // while Compare shows Motionade's preview, playback begun inside it stays inside it
  function followLoop(segments: readonly ExportSegment[] | null, at: number | null): void {
    const range = readyRange();
    const playing = host.playing();
    const inside = range && at !== null && at >= range.start - LOOP_EARLY && at < range.start + range.seconds;
    if (playing && !wasPlaying) looping = Boolean(inside);
    wasPlaying = playing;
    if (!range || !looping || !playing) return;
    if (reachedPieceEnd(range, at)) {
      const now = performance.now();
      if (now - loopedAt < LOOP_SETTLE_MS) return;
      loopedAt = now;
      const first = pieceSpans(segments, range)[0];
      if (first) host.continueAt(first.start);
    } else if (!inside && at !== null && performance.now() - loopedAt > LOOP_SETTLE_MS) {
      // the playhead was moved away
      looping = false;
    }
  }

  function keepInStep(video: HTMLVideoElement, local: number): void {
    if (host.playing()) {
      if (video.paused) void video.play().catch(() => {});
      if (Math.abs(video.currentTime - local) > PLAYING_DRIFT) video.currentTime = local;
    } else {
      if (!video.paused) video.pause();
      if (!video.seeking && Math.abs(video.currentTime - local) > PAUSED_DRIFT) video.currentTime = local;
    }
  }

  function hideLayer(): void {
    if (layer && !layer.hidden) {
      layer.hidden = true;
      layer.pause();
    }
  }

  function followMotionade(request: PlanRequest, key: string, full: string, at: number | null): void {
    const ours = session !== 0 && sessionKey === key;
    if (ours) {
      encodeNext(request, full, at);
      if (!making) paintStatus();
    }
    const chunk = ours ? chunkAt(at) : null;
    if (chunk && at !== null) {
      waitingFor = "";
      clearTimeout(timer);
      timer = 0;
      showChunk(chunk);
      const onScreen = piece && piece.start === chunk.start ? layer : null;
      if (onScreen) {
        keepInStep(onScreen, at - chunk.start);
      } else {
        hideLayer();
      }
      // the next chunk loads ahead, so playing across the join shows no gap
      const following = chunks[chunk.index + 1];
      if (following && !loading && host.playing() && chunk.start + chunk.seconds - at < PRELOAD_SECONDS) {
        loadIncoming(version() === "size" && following.encoded ? following.encoded : following.quick);
      }
      return;
    }
    hideLayer();
    if (at === null || making === key || stopped) return;
    // still on its way: the run reaches this part by itself
    if (ours && rendering && at >= sessionStart && at < sessionStart + sessionSeconds) return;
    if (stageFor !== key) setStage("");
    // a playing preview carries on, and the piece is made where it stops
    if (!host.playing()) schedule(request, key, at);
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
    const { request, key, full } = read;
    const segments = (request["segments"] as ExportSegment[] | null | undefined) ?? null;
    const at = exportTimeAt(segments, host.playhead());
    const motionade = isMotionade(request);
    if (session && !motionade) endSession();
    paintBand();
    followLoop(segments, at);
    if (motionade) {
      followMotionade(request, key, full, at);
      return;
    }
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
      keepInStep(layer, local);
      return;
    }
    // outside the piece, or the settings changed: the export side waits for a new one
    hideLayer();
    if (at === null || making === key || stopped) return;
    if (stageFor !== key) setStage("");
    // a playing preview carries on, and the piece is made where it stops
    if (!host.playing()) schedule(request, key, at);
  }

  function show(): void {
    shown = true;
    stopped = false;
    waitingFor = "";
    divider.show(split, label());
    paintName();
    placeClip();
    if (!frame) frame = requestAnimationFrame(follow);
  }

  function hide(): void {
    shown = false;
    stopped = false;
    ticket++;
    making = "";
    wasPlaying = false;
    endSession();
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
      paintName();
    }
  }

  return { on: () => shown, toggle, refresh };
}
